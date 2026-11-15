"""Autenticação: senha, login, bloqueio por força bruta, sessão e troca de senha.

Cada teste é uma evidência de um controle (ver docs/seguranca.md): hash forte, mensagem
de erro que não revela se o usuário existe, bloqueio de conta, limite por IP, expiração e
revogação de sessão, cookie com flags certas.
"""
from datetime import timedelta

import pytest

from seguranca import config, service
from seguranca.models import Auditoria, Sessao, Usuario, agora_utc
from tests.helpers import SENHA, criar_usuario, csrf, login


# ---------------------------------------------------------------- senhas
def test_senha_e_guardada_como_hash_argon2id_nunca_em_claro(sessao_db):
    u = criar_usuario(sessao_db)
    assert u.senha_hash.startswith("$argon2id$")
    assert SENHA not in u.senha_hash
    assert service.verificar_senha(u.senha_hash, SENHA)
    assert not service.verificar_senha(u.senha_hash, SENHA + "x")


def test_mesma_senha_gera_hashes_diferentes_por_causa_do_sal(sessao_db):
    a, b = criar_usuario(sessao_db, "ana"), criar_usuario(sessao_db, "beto")
    assert a.senha_hash != b.senha_hash


@pytest.mark.parametrize(
    "senha, username",
    [
        ("curta1", "ana"),  # < 10 caracteres
        ("1234567890", "ana"),  # comum e só números
        ("senha12345", "ana"),  # lista de senhas comuns
        ("xAna-Forte-99", "ana"),  # contém o nome de usuário
        ("aaaaaaaaaaaa", "ana"),  # repetitiva
        ("9" * 200, "ana"),  # grande demais (DoS no hash)
    ],
)
def test_politica_de_senha_recusa_senhas_fracas(senha, username):
    assert service.validar_senha(senha, username) is not None


def test_politica_de_senha_aceita_frase_longa():
    assert service.validar_senha("cavalo bateria grampo certo", "ana") is None


def test_senha_temporaria_gerada_sempre_passa_na_propria_politica():
    for _ in range(50):
        assert service.validar_senha(service.gerar_senha_temporaria(), "ana") is None


# ---------------------------------------------------------------- login
def test_senha_certa_so_abre_a_etapa_seguinte_nao_o_sistema(cliente, sessao_db):
    criar_usuario(sessao_db, "ana", "analista")
    r = cliente.post("/auth/login", json={"username": "ana", "senha": SENHA})
    assert r.status_code == 200
    corpo = r.json()
    assert corpo["mfa_etapa"] == "configurar" and len(corpo["csrf_token"]) >= 32
    assert "username" not in corpo and "permissoes" not in corpo  # nada do usuário vaza antes da 2ª etapa
    assert "hash" not in r.text and "$argon2" not in r.text and SENHA not in r.text
    assert cliente.get("/auth/me").status_code == 401  # a pré-sessão não abre rota nenhuma


def test_login_completo_devolve_usuario_permissoes_e_csrf(cliente, sessao_db):
    criar_usuario(sessao_db, "ana", "analista")
    login(cliente, "ana")
    corpo = cliente.get("/auth/me").json()
    assert corpo["username"] == "ana" and corpo["papel"] == "analista" and corpo["mfa_ativo"] is True
    assert "coleta:importar" in corpo["permissoes"] and "usuarios:gerir" not in corpo["permissoes"]
    assert len(corpo["csrf_token"]) >= 32


def test_cookie_de_sessao_e_httponly_samesite_strict(cliente, sessao_db):
    criar_usuario(sessao_db)
    r = cliente.post("/auth/login", json={"username": "ana", "senha": SENHA})
    cookie = r.headers["set-cookie"].lower()
    assert f"{config.COOKIE_SESSAO}=" in cookie
    assert "httponly" in cookie and "samesite=strict" in cookie and "path=/" in cookie


def test_so_o_hash_do_token_fica_no_banco(cliente, sessao_db):
    criar_usuario(sessao_db)
    cliente.post("/auth/login", json={"username": "ana", "senha": SENHA})
    token = cliente.cookies.get(config.COOKIE_SESSAO)
    ids = [s.id for s in sessao_db.query(Sessao).all()]
    assert token not in ids and len(ids) == 1 and len(ids[0]) == 64  # sha256 em hex


@pytest.mark.parametrize("username, senha", [("ana", "senha-errada-123"), ("fantasma", SENHA)])
def test_erro_de_login_e_identico_pra_usuario_inexistente_e_senha_errada(cliente, sessao_db, username, senha):
    criar_usuario(sessao_db, "ana")
    r = cliente.post("/auth/login", json={"username": username, "senha": senha})
    assert r.status_code == 401
    assert r.json() == {"detail": "Usuário ou senha inválidos."}


def test_login_com_json_invalido_ou_campo_extra_e_recusado(cliente, sessao_db):
    assert cliente.post("/auth/login", json={"username": "ana"}).status_code == 422
    assert cliente.post("/auth/login", json={"username": "ana", "senha": "x", "papel": "admin"}).status_code == 422


def test_usuario_desativado_nao_entra(cliente, sessao_db):
    u = criar_usuario(sessao_db)
    u.ativo = False
    sessao_db.commit()
    assert cliente.post("/auth/login", json={"username": "ana", "senha": SENHA}).status_code == 401


def test_username_e_normalizado_sem_diferenciar_caixa(cliente, sessao_db):
    criar_usuario(sessao_db, "ana")
    assert cliente.post("/auth/login", json={"username": "  ANA ", "senha": SENHA}).status_code == 200


# ---------------------------------------------------------------- força bruta
def test_conta_e_bloqueada_apos_falhas_seguidas_mesmo_com_a_senha_certa(cliente, sessao_db):
    criar_usuario(sessao_db)
    for _ in range(config.LOGIN_MAX_FALHAS):
        assert cliente.post("/auth/login", json={"username": "ana", "senha": "errada-errada-1"}).status_code == 401
    # agora a senha CERTA também é recusada, com a mesma mensagem (não revela o bloqueio)
    r = cliente.post("/auth/login", json={"username": "ana", "senha": SENHA})
    assert r.status_code == 401 and r.json()["detail"] == "Usuário ou senha inválidos."
    acoes = [a.acao for a in sessao_db.query(Auditoria).all()]
    assert "conta_bloqueada" in acoes and "login_bloqueado" in acoes


def test_bloqueio_expira_com_o_tempo(cliente, sessao_db, monkeypatch):
    criar_usuario(sessao_db)
    for _ in range(config.LOGIN_MAX_FALHAS):
        cliente.post("/auth/login", json={"username": "ana", "senha": "errada-errada-1"})
    futuro = agora_utc() + timedelta(minutes=config.LOGIN_BLOQUEIO_MIN + 1)
    monkeypatch.setattr(service, "agora_utc", lambda: futuro)
    assert cliente.post("/auth/login", json={"username": "ana", "senha": SENHA}).status_code == 200


def test_login_ok_zera_o_contador_de_falhas(cliente, sessao_db):
    criar_usuario(sessao_db)
    for _ in range(config.LOGIN_MAX_FALHAS - 1):
        cliente.post("/auth/login", json={"username": "ana", "senha": "errada-errada-1"})
    # a senha certa sozinha NÃO zera (senão dava pra chutar códigos sem limite)...
    assert cliente.post("/auth/login", json={"username": "ana", "senha": SENHA}).status_code == 200
    sessao_db.expire_all()
    assert sessao_db.query(Usuario).one().falhas_login == config.LOGIN_MAX_FALHAS - 1
    # ...só zera quando a 2ª etapa também passa
    login(cliente)
    sessao_db.expire_all()
    assert sessao_db.query(Usuario).one().falhas_login == 0


def test_limite_de_tentativas_por_ip_devolve_429(cliente, sessao_db):
    for _ in range(config.LOGIN_IP_MAX):
        cliente.post("/auth/login", json={"username": "x" * 5, "senha": "qualquer-coisa-1"})
    r = cliente.post("/auth/login", json={"username": "ana", "senha": SENHA})
    assert r.status_code == 429 and "Retry-After" in r.headers


# ---------------------------------------------------------------- sessão
def test_sem_cookie_nao_autentica(cliente):
    assert cliente.get("/auth/me").status_code == 401


def test_cookie_forjado_nao_autentica(cliente, sessao_db):
    cliente.cookies.set(config.COOKIE_SESSAO, "token-inventado")
    assert cliente.get("/auth/me").status_code == 401


def test_logout_revoga_a_sessao_no_servidor(cliente, sessao_db):
    criar_usuario(sessao_db)
    token = login(cliente)
    cookie = cliente.cookies.get(config.COOKIE_SESSAO)
    assert cliente.post("/auth/logout", headers=csrf(token)).status_code == 200
    # mesmo reapresentando o cookie antigo, a sessão já não vale
    cliente.cookies.set(config.COOKIE_SESSAO, cookie)
    assert cliente.get("/auth/me").status_code == 401


def test_sessao_expira_por_inatividade(cliente, sessao_db, monkeypatch):
    criar_usuario(sessao_db)
    login(cliente)
    futuro = agora_utc() + timedelta(minutes=config.SESSAO_OCIOSA_MIN + 1)
    monkeypatch.setattr(service, "agora_utc", lambda: futuro)
    assert cliente.get("/auth/me").status_code == 401


def test_sessao_expira_no_limite_absoluto_mesmo_com_uso_constante(cliente, sessao_db, monkeypatch):
    criar_usuario(sessao_db)
    login(cliente)
    inicio = agora_utc()
    # usa a cada 20 min (nunca ocioso) até passar de 8h
    for minutos in range(20, config.SESSAO_MAX_HORAS * 60, 20):
        monkeypatch.setattr(service, "agora_utc", lambda m=minutos: inicio + timedelta(minutes=m))
        assert cliente.get("/auth/me").status_code == 200
    monkeypatch.setattr(service, "agora_utc", lambda: inicio + timedelta(hours=config.SESSAO_MAX_HORAS, minutes=1))
    assert cliente.get("/auth/me").status_code == 401


def test_desativar_o_usuario_derruba_a_sessao_dele(cliente, sessao_db):
    u = criar_usuario(sessao_db)
    login(cliente)
    u.ativo = False
    sessao_db.commit()
    assert cliente.get("/auth/me").status_code == 401


# ---------------------------------------------------------------- troca de senha
def test_trocar_senha_exige_a_atual_e_aplica_a_politica(cliente, sessao_db):
    criar_usuario(sessao_db)
    h = csrf(login(cliente))
    assert cliente.post("/auth/trocar-senha", headers=h, json={"senha_atual": "errada-errada-1", "nova_senha": "Nova-Senha-456"}).status_code == 403
    assert cliente.post("/auth/trocar-senha", headers=h, json={"senha_atual": SENHA, "nova_senha": "curta"}).status_code == 422
    assert cliente.post("/auth/trocar-senha", headers=h, json={"senha_atual": SENHA, "nova_senha": SENHA}).status_code == 422
    assert cliente.post("/auth/trocar-senha", headers=h, json={"senha_atual": SENHA, "nova_senha": "Nova-Senha-456"}).status_code == 200


def test_trocar_senha_derruba_as_outras_sessoes(sessao_db, app_db):
    from fastapi.testclient import TestClient

    from main import app

    criar_usuario(sessao_db)
    a, b = TestClient(app), TestClient(app)  # dois navegadores do mesmo usuário
    h = csrf(login(a))
    login(b)
    assert b.get("/auth/me").status_code == 200
    a.post("/auth/trocar-senha", headers=h, json={"senha_atual": SENHA, "nova_senha": "Nova-Senha-456"})
    assert a.get("/auth/me").status_code == 200  # a sessão atual continua
    assert b.get("/auth/me").status_code == 401  # a outra caiu


def test_senha_temporaria_bloqueia_tudo_ate_trocar(cliente, sessao_db):
    criar_usuario(sessao_db, troca=True)
    h = csrf(login(cliente))
    me = cliente.get("/auth/me").json()
    assert me["troca_senha_obrigatoria"] is True
    r = cliente.get("/coleta/bairros")
    assert r.status_code == 403 and "senha" in r.json()["detail"].lower()
    cliente.post("/auth/trocar-senha", headers=h, json={"senha_atual": SENHA, "nova_senha": "Nova-Senha-456"})
    assert cliente.get("/coleta/bairros").status_code == 200


# ---------------------------------------------------------------- trilha de auditoria
def test_login_falho_e_bem_sucedido_ficam_na_auditoria_sem_senha(cliente, sessao_db):
    criar_usuario(sessao_db)
    cliente.post("/auth/login", json={"username": "ana", "senha": "errada-errada-1"})
    login(cliente)
    linhas = sessao_db.query(Auditoria).order_by(Auditoria.id).all()
    acoes = [(a.acao, a.sucesso) for a in linhas]
    assert acoes[0] == ("login_falha", False) and ("login_senha_ok", True) in acoes and acoes[-1] == ("login", True)
    tudo = " ".join(f"{a.acao}{a.detalhe}{a.username}" for a in linhas)
    assert SENHA not in tudo and "errada-errada-1" not in tudo


def test_auditoria_descarta_chaves_sensiveis_e_caracteres_de_controle(sessao_db):
    service.registrar_auditoria(
        sessao_db, "teste", username="a\nb\x00c", detalhe={"senha": "segredo", "token": "t", "ok": 1}
    )
    linha = sessao_db.query(Auditoria).one()
    assert "segredo" not in linha.detalhe and '"ok": 1' in linha.detalhe
    assert linha.username == "abc"


# ---------------------------------------------------------------- criação do primeiro admin (CLI)
def test_cli_cria_o_primeiro_admin_e_ele_consegue_entrar(cliente, app_db, monkeypatch, capsys):
    """Regressão: o CLI imprimia o resultado depois de fechar a sessão e estourava
    DetachedInstanceError -- o usuário era criado, mas o comando terminava com erro."""
    import io

    from seguranca import criar_usuario

    monkeypatch.setattr("sys.stdin", io.StringIO(SENHA + "\n"))
    codigo = criar_usuario.main(["--username", "Primeiro.Admin", "--nome", "Primeiro", "--papel", "admin", "--senha-stdin"])
    saida = capsys.readouterr()
    assert codigo == 0 and "primeiro.admin" in saida.out and SENHA not in saida.out + saida.err
    assert login(cliente, "primeiro.admin")  # entra com a senha que foi dada


def test_cli_recusa_senha_fraca_e_papel_invalido(app_db, monkeypatch, capsys):
    import io

    from seguranca import criar_usuario

    monkeypatch.setattr("sys.stdin", io.StringIO("curta\n"))
    assert criar_usuario.main(["--username", "fraco", "--nome", "F", "--papel", "admin", "--senha-stdin"]) == 1
    assert "pelo menos" in capsys.readouterr().err
    with pytest.raises(SystemExit):  # argparse recusa perfil que não existe
        criar_usuario.main(["--username", "x", "--nome", "X", "--papel", "dono", "--senha-stdin"])


def test_cli_ignora_bom_inicial_que_o_powershell_acrescenta_a_senha(cliente, app_db, monkeypatch):
    import io

    from seguranca import criar_usuario

    monkeypatch.setattr("sys.stdin", io.StringIO("\ufeff" + SENHA + "\r\n"))
    assert criar_usuario.main(["--username", "com.bom", "--nome", "B", "--papel", "gestor", "--senha-stdin"]) == 0
    assert login(cliente, "com.bom")  # entra com a senha DIGITADA, sem o BOM
