"""Verificação em duas etapas (obrigatória pra todos) e limitador de taxa persistente."""
import base64

import pytest

from seguranca import config, mfa, service
from seguranca.models import Auditoria, CodigoRecuperacao, EventoLimiteTaxa, Sessao, Usuario
from tests.helpers import SENHA, criar_usuario, csrf, login


# ---------------------------------------------------------------- TOTP (RFC 6238)
def test_totp_bate_com_os_vetores_oficiais_da_rfc_6238():
    segredo = base64.b32encode(b"12345678901234567890").decode()
    # RFC 6238, Apêndice B (SHA-1, 8 dígitos truncados pra 6): t=59 s e t=1111111109 s
    assert mfa.codigo_totp(segredo, 59 // 30) == "287082"
    assert mfa.codigo_totp(segredo, 1111111109 // 30) == "081804"
    assert mfa.codigo_totp(segredo, 1234567890 // 30) == "005924"


def test_totp_aceita_janela_de_um_passo_e_recusa_alem():
    s = mfa.gerar_segredo()
    agora = 1_700_000_000
    p = mfa.passo_atual(agora)
    assert mfa.verificar_totp(s, mfa.codigo_totp(s, p), agora=agora) == p
    assert mfa.verificar_totp(s, mfa.codigo_totp(s, p - 1), agora=agora) == p - 1
    assert mfa.verificar_totp(s, mfa.codigo_totp(s, p + 1), agora=agora) == p + 1
    assert mfa.verificar_totp(s, mfa.codigo_totp(s, p - 2), agora=agora) is None
    assert mfa.verificar_totp(s, "12345", agora=agora) is None and mfa.verificar_totp(s, "abcdef", agora=agora) is None


def test_totp_nao_aceita_o_mesmo_passo_duas_vezes_anti_replay():
    s = mfa.gerar_segredo()
    agora = 1_700_000_000
    p = mfa.passo_atual(agora)
    assert mfa.verificar_totp(s, mfa.codigo_totp(s, p), ultimo_passo=p, agora=agora) is None


def test_segredo_e_guardado_cifrado_no_banco(cliente, sessao_db):
    criar_usuario(sessao_db)
    login(cliente)
    sessao_db.expire_all()
    u = sessao_db.query(Usuario).one()
    from tests.helpers import _SEGREDOS_MFA

    assert _SEGREDOS_MFA["ana"] not in u.mfa_segredo  # nada de base32 em claro
    assert mfa.decifrar(u.mfa_segredo) == _SEGREDOS_MFA["ana"]


# ---------------------------------------------------------------- fluxo
def test_primeiro_acesso_pede_cadastro_e_devolve_codigos_de_recuperacao(cliente, sessao_db):
    criar_usuario(sessao_db)
    r = cliente.post("/auth/login", json={"username": "ana", "senha": SENHA})
    assert r.json()["mfa_etapa"] == "configurar"
    h = csrf(r.json()["csrf_token"])
    ini = cliente.post("/auth/mfa/iniciar", headers=h).json()
    assert ini["uri"].startswith("otpauth://totp/") and ini["segredo"] in ini["uri"] and len(ini["qr"]) > 20
    codigo = mfa.codigo_totp(ini["segredo"], mfa.passo_atual())
    ok = cliente.post("/auth/mfa/confirmar", json={"codigo": codigo}, headers=h)
    assert ok.status_code == 200
    codigos = ok.json()["codigos_recuperacao"]
    assert len(codigos) == config.MFA_QTD_CODIGOS_RECUPERACAO and len(set(codigos)) == len(codigos)
    sessao_db.expire_all()
    # só o hash dos códigos de recuperação fica guardado
    guardados = {c.codigo_hash for c in sessao_db.query(CodigoRecuperacao).all()}
    assert all(c not in guardados for c in codigos) and len(guardados) == len(codigos)
    assert cliente.get("/auth/me").status_code == 200


def test_pre_sessao_nao_abre_nenhuma_rota_de_dado(cliente, sessao_db):
    criar_usuario(sessao_db)
    cliente.post("/auth/login", json={"username": "ana", "senha": SENHA})
    for rota in ("/auth/me", "/dashboard/risco-por-bairro", "/coleta/bairros", "/usuarios", "/auditoria"):
        assert cliente.get(rota).status_code == 401, rota


def test_codigo_errado_nao_conclui_o_login(cliente, sessao_db):
    criar_usuario(sessao_db)
    login(cliente)
    cliente.post("/auth/logout", headers=csrf(cliente.get("/auth/me").json()["csrf_token"]))
    r = cliente.post("/auth/login", json={"username": "ana", "senha": SENHA})
    assert r.json()["mfa_etapa"] == "verificar"
    h = csrf(r.json()["csrf_token"])
    assert cliente.post("/auth/mfa/verificar", json={"codigo": "000000"}, headers=h).status_code == 401
    assert cliente.get("/auth/me").status_code == 401


def test_o_mesmo_codigo_nao_vale_duas_vezes(cliente, sessao_db):
    criar_usuario(sessao_db)
    login(cliente)  # consome o código do passo atual
    sessao_db.expire_all()
    u = sessao_db.query(Usuario).one()
    segredo = mfa.decifrar(u.mfa_segredo)
    cliente.post("/auth/logout", headers=csrf(cliente.get("/auth/me").json()["csrf_token"]))
    r = cliente.post("/auth/login", json={"username": "ana", "senha": SENHA})
    h = csrf(r.json()["csrf_token"])
    reutilizado = mfa.codigo_totp(segredo, u.mfa_ultimo_passo)
    assert cliente.post("/auth/mfa/verificar", json={"codigo": reutilizado}, headers=h).status_code == 401


def test_codigo_de_recuperacao_funciona_uma_vez_so(cliente, sessao_db):
    criar_usuario(sessao_db)
    r = cliente.post("/auth/login", json={"username": "ana", "senha": SENHA})
    h = csrf(r.json()["csrf_token"])
    seg = cliente.post("/auth/mfa/iniciar", headers=h).json()["segredo"]
    codigos = cliente.post("/auth/mfa/confirmar", json={"codigo": mfa.codigo_totp(seg, mfa.passo_atual())}, headers=h).json()["codigos_recuperacao"]
    cliente.post("/auth/logout", headers=csrf(cliente.get("/auth/me").json()["csrf_token"]))

    for esperado in (200, 401):
        r = cliente.post("/auth/login", json={"username": "ana", "senha": SENHA})
        h = csrf(r.json()["csrf_token"])
        assert cliente.post("/auth/mfa/verificar", json={"codigo": codigos[0].upper()}, headers=h).status_code == esperado
        if esperado == 200:
            cliente.post("/auth/logout", headers=csrf(cliente.get("/auth/me").json()["csrf_token"]))
    assert "mfa_codigo_recuperacao_usado" in [a.acao for a in sessao_db.query(Auditoria).all()]


def test_token_de_sessao_muda_ao_concluir_a_2a_etapa(cliente, sessao_db):
    criar_usuario(sessao_db)
    cliente.post("/auth/login", json={"username": "ana", "senha": SENHA})
    pre = cliente.cookies.get(config.COOKIE_SESSAO)
    login(cliente)
    assert cliente.cookies.get(config.COOKIE_SESSAO) != pre  # contra fixação de sessão
    cliente.cookies.set(config.COOKIE_SESSAO, pre)
    assert cliente.get("/auth/me").status_code == 401  # a pré-sessão foi revogada


def test_pre_sessao_vence_em_poucos_minutos(cliente, sessao_db):
    criar_usuario(sessao_db)
    cliente.post("/auth/login", json={"username": "ana", "senha": SENHA})
    s = sessao_db.query(Sessao).one()
    assert (s.expira_em - s.criado_em).total_seconds() <= config.MFA_PRE_SESSAO_MIN * 60 + 1 and s.mfa_ok is False


def test_cinco_codigos_errados_bloqueiam_a_conta(cliente, sessao_db):
    criar_usuario(sessao_db)
    login(cliente)
    cliente.post("/auth/logout", headers=csrf(cliente.get("/auth/me").json()["csrf_token"]))
    for _ in range(config.LOGIN_MAX_FALHAS):
        r = cliente.post("/auth/login", json={"username": "ana", "senha": SENHA})
        if r.status_code != 200:
            break
        cliente.post("/auth/mfa/verificar", json={"codigo": "000000"}, headers=csrf(r.json()["csrf_token"]))
    # senha certa, mas a conta está bloqueada: mesma mensagem genérica de sempre
    assert cliente.post("/auth/login", json={"username": "ana", "senha": SENHA}).status_code == 401
    assert "conta_bloqueada" in [a.acao for a in sessao_db.query(Auditoria).all()]


def test_limite_de_tentativas_de_codigo_por_usuario(cliente, sessao_db):
    criar_usuario(sessao_db)
    login(cliente)
    h = csrf(cliente.get("/auth/me").json()["csrf_token"])
    for _ in range(config.MFA_TENTATIVAS_IP_MAX):
        cliente.post("/auth/mfa/novos-codigos", json={"codigo": "000000"}, headers=h)
    r = cliente.post("/auth/mfa/novos-codigos", json={"codigo": "000000"}, headers=h)
    assert r.status_code == 429


def test_novos_codigos_exigem_codigo_do_app_e_invalidam_os_antigos(cliente, sessao_db):
    criar_usuario(sessao_db)
    h = csrf(login(cliente))
    from tests.helpers import _SEGREDOS_MFA, _codigo_agora

    assert cliente.post("/auth/mfa/novos-codigos", json={"codigo": "000000"}, headers=h).status_code == 403
    antes = {c.codigo_hash for c in sessao_db.query(CodigoRecuperacao).all()}
    r = cliente.post("/auth/mfa/novos-codigos", json={"codigo": _codigo_agora("ana")}, headers=h)
    assert r.status_code == 200 and len(r.json()["codigos_recuperacao"]) == config.MFA_QTD_CODIGOS_RECUPERACAO
    sessao_db.expire_all()
    depois = {c.codigo_hash for c in sessao_db.query(CodigoRecuperacao).all()}
    assert antes.isdisjoint(depois)
    assert "ana" in _SEGREDOS_MFA


def test_admin_redefine_mfa_e_a_pessoa_cadastra_de_novo(cliente, sessao_db):
    from fastapi.testclient import TestClient

    from main import app

    criar_usuario(sessao_db, "chefe", "admin")
    criar_usuario(sessao_db, "beto", "agente")
    beto = TestClient(app)
    login(beto, "beto")
    h = csrf(login(cliente, "chefe"))
    alvo = sessao_db.query(Usuario).filter_by(username="beto").one()
    assert cliente.post(f"/usuarios/{alvo.id}/redefinir-mfa", headers=h).status_code == 200
    sessao_db.expire_all()
    alvo = sessao_db.query(Usuario).filter_by(username="beto").one()
    assert alvo.mfa_ativo is False and alvo.mfa_segredo is None
    assert sessao_db.query(CodigoRecuperacao).filter_by(usuario_id=alvo.id).count() == 0
    assert beto.get("/auth/me").status_code == 401  # sessões derrubadas
    assert beto.post("/auth/login", json={"username": "beto", "senha": SENHA}).json()["mfa_etapa"] == "configurar"
    assert "mfa_redefinida" in [a.acao for a in sessao_db.query(Auditoria).all()]


def test_so_admin_redefine_mfa(cliente, sessao_db):
    criar_usuario(sessao_db, "beto", "agente")
    alvo = criar_usuario(sessao_db, "caio", "agente")
    h = csrf(login(cliente, "beto"))
    assert cliente.post(f"/usuarios/{alvo.id}/redefinir-mfa", headers=h).status_code == 403


def test_rotas_de_mfa_sem_sessao_dao_401(cliente):
    for rota in ("/auth/mfa/iniciar", "/auth/mfa/confirmar", "/auth/mfa/verificar"):
        assert cliente.post(rota, json={"codigo": "123456"}).status_code == 401


def test_nao_da_pra_cadastrar_mfa_de_novo_com_ela_ativa(cliente, sessao_db):
    criar_usuario(sessao_db)
    login(cliente)
    h = csrf(cliente.get("/auth/me").json()["csrf_token"])
    assert cliente.post("/auth/mfa/iniciar", headers=h).status_code == 409  # sessão completa não passa em pre_mfa


def test_codigo_nunca_aparece_na_auditoria(cliente, sessao_db):
    criar_usuario(sessao_db)
    login(cliente)
    from tests.helpers import _SEGREDOS_MFA

    tudo = " ".join(f"{a.acao}{a.detalhe}" for a in sessao_db.query(Auditoria).all())
    assert _SEGREDOS_MFA["ana"] not in tudo


# ---------------------------------------------------------------- limitador persistente
def test_limitador_guarda_o_estado_no_banco_e_sobrevive_a_reinicio(sessao_db):
    lim = service.LimitadorTaxa("teste", 3, 60)
    assert [lim.permitir("k") for _ in range(4)] == [True, True, True, False]
    # "reinício": outra instância (memória zerada) enxerga as mesmas tentativas, porque estão no banco
    outro = service.LimitadorTaxa("teste", 3, 60)
    assert outro.permitir("k") is False
    assert sessao_db.query(EventoLimiteTaxa).filter(EventoLimiteTaxa.chave == "teste:k").count() == 3


def test_limitador_libera_depois_da_janela(sessao_db, monkeypatch):
    lim = service.LimitadorTaxa("janela", 1, 60)
    assert lim.permitir("k") and not lim.permitir("k")
    monkeypatch.setattr(service, "_relogio", lambda: __import__("time").time() + 61)
    assert lim.permitir("k")


def test_limitador_separa_chaves_e_nomes(sessao_db):
    a, b = service.LimitadorTaxa("a", 1, 60), service.LimitadorTaxa("b", 1, 60)
    assert a.permitir("x") and not a.permitir("x")
    assert a.permitir("y") and b.permitir("x")
    a.zerar()
    assert a.permitir("x") and not b.permitir("x")  # zerar "a" não encosta no "b"
