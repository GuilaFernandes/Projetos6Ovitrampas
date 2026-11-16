"""Camadas extras de segurança: criptografia de campos e rotação de chaves, cadeia de integridade da
auditoria, esteganografia (marca d'água) e reautenticação por código (step-up)."""
import base64
import io
import os
from datetime import timedelta

import numpy as np
import pytest
from cryptography.fernet import Fernet
from PIL import Image
from sqlalchemy import text

from seguranca import config, cripto, estego, mfa, rotacionar_chaves, service
from seguranca.models import Auditoria, Sessao, Usuario, agora_utc
from shared.database import SessionLocal, engine
from tests.helpers import SENHA, _SEGREDOS_MFA, criar_usuario, csrf, entrar_como


def _chave_nova() -> str:
    return Fernet.generate_key().decode()


@pytest.fixture()
def chaves():
    """Troca a lista de chaves-mestras durante o teste e restaura no fim."""
    original = config.MFA_CHAVE_ENV

    def usar(*lista):
        config.MFA_CHAVE_ENV = ",".join(lista)
        cripto.esquecer_cache()

    yield usar
    config.MFA_CHAVE_ENV = original
    cripto.esquecer_cache()


# ============================================================ criptografia de campos
def test_subchaves_sao_deterministicas_e_diferentes_por_finalidade():
    assert cripto.subchave("campos") == cripto.subchave("campos")
    assert len({cripto.subchave(p) for p in ("campos", "auditoria", "estego", "estego-ordem")}) == 4
    assert len(cripto.subchave("campos")) == 32


def test_campo_pessoal_vai_cifrado_para_o_banco_e_volta_em_claro(sessao_db):
    criar_usuario(sessao_db, "ana")
    bruto = sessao_db.execute(text("SELECT nome FROM usuarios")).scalar()
    assert bruto.startswith(cripto.PREFIXO) and "Pessoa ana" not in bruto  # no banco: cifrado
    sessao_db.expire_all()
    assert sessao_db.query(Usuario).one().nome == "Pessoa ana"  # no código: em claro


def test_ip_da_auditoria_e_da_sessao_ficam_cifrados(cliente, sessao_db):
    entrar_como(cliente, sessao_db, "gestor")
    ips = [r[0] for r in sessao_db.execute(text("SELECT ip FROM auditoria WHERE ip IS NOT NULL"))]
    assert ips and all(i.startswith(cripto.PREFIXO) for i in ips)
    uas = [r[0] for r in sessao_db.execute(text("SELECT user_agent FROM sessoes WHERE user_agent IS NOT NULL"))]
    assert uas and all(u.startswith(cripto.PREFIXO) for u in uas)


def test_valor_antigo_em_claro_continua_legivel_e_o_cifrar_legado_converte(sessao_db):
    criar_usuario(sessao_db, "ana")
    sessao_db.execute(text("UPDATE usuarios SET nome = 'Maria em claro'"))
    sessao_db.commit()
    sessao_db.expire_all()
    assert sessao_db.query(Usuario).one().nome == "Maria em claro"  # legível mesmo sem prefixo
    assert rotacionar_chaves.cifrar_legado(engine) == 1
    assert sessao_db.execute(text("SELECT nome FROM usuarios")).scalar().startswith(cripto.PREFIXO)
    assert rotacionar_chaves.cifrar_legado(engine) == 0  # idempotente


def test_adulterar_o_campo_cifrado_e_detectado(sessao_db):
    criar_usuario(sessao_db, "ana")
    bruto = sessao_db.execute(text("SELECT nome FROM usuarios")).scalar()
    adulterado = bruto[:-6] + ("AAAAAA" if not bruto.endswith("AAAAAA") else "BBBBBB")
    sessao_db.execute(text("UPDATE usuarios SET nome = :n"), {"n": adulterado})
    sessao_db.commit()
    sessao_db.expire_all()
    assert "ilegível" in sessao_db.query(Usuario).one().nome  # a autenticação do Fernet barra a troca


def test_chave_errada_nao_decifra(chaves):
    token = cripto.cifrar_campo("segredo")
    chaves(_chave_nova())
    assert "ilegível" in cripto.decifrar_campo(token)


def test_rotacao_de_chave_nao_perde_nada(chaves, sessao_db):
    antiga = config.MFA_CHAVE_ENV
    criar_usuario(sessao_db, "ana")
    seg = mfa.gerar_segredo()
    sessao_db.query(Usuario).update({Usuario.mfa_segredo: mfa.cifrar(seg), Usuario.mfa_ativo: True})
    sessao_db.commit()

    nova = _chave_nova()
    chaves(nova, antiga)  # a nova na frente, a antiga ainda lida
    sessao_db.expire_all()
    u = sessao_db.query(Usuario).one()
    assert u.nome == "Pessoa ana" and mfa.decifrar(u.mfa_segredo) == seg  # tudo ainda abre
    assert cripto.precisa_recifrar(sessao_db.execute(text("SELECT nome FROM usuarios")).scalar())

    resumo = rotacionar_chaves.recifrar_tudo(engine)
    assert resumo["segredos_mfa_recifrados"] == 1 and resumo["campos_recifrados"] >= 1
    assert not cripto.precisa_recifrar(sessao_db.execute(text("SELECT nome FROM usuarios")).scalar())

    chaves(nova)  # agora dá pra descartar a antiga
    sessao_db.expire_all()
    u = sessao_db.query(Usuario).one()
    assert u.nome == "Pessoa ana" and mfa.decifrar(u.mfa_segredo) == seg


def test_chave_mestra_invalida_e_recusada(chaves):
    chaves(base64.urlsafe_b64encode(b"curta").decode())
    with pytest.raises(ValueError):
        cripto.mestras()


# ============================================================ cadeia de integridade da auditoria
def _grava(db, n=5):
    for i in range(n):
        service.registrar_auditoria(db, f"acao_{i}", username="ana", ip="10.0.0.1", detalhe={"i": i})


def test_trilha_integra_encadeia_cada_registro_no_anterior(sessao_db):
    _grava(sessao_db)
    r = service.verificar_trilha(sessao_db)
    assert r["ok"] and r["registros_na_cadeia"] == 5 and r["quebra"] is None
    linhas = sessao_db.query(Auditoria).order_by(Auditoria.id).all()
    assert linhas[0].hash_anterior == service.HASH_INICIAL
    assert all(linhas[i].hash_anterior == linhas[i - 1].hash_registro for i in range(1, 5))


def test_editar_um_registro_quebra_a_cadeia_e_aponta_qual(sessao_db):
    _grava(sessao_db)
    alvo = sessao_db.query(Auditoria).order_by(Auditoria.id).all()[2]
    sessao_db.execute(text("UPDATE auditoria SET acao = 'nada_aqui' WHERE id = :i"), {"i": alvo.id})
    sessao_db.commit()
    r = service.verificar_trilha(sessao_db)
    assert not r["ok"] and r["quebra"]["id"] == alvo.id and "alterado" in r["quebra"]["motivo"]


def test_apagar_um_registro_do_meio_quebra_a_cadeia(sessao_db):
    _grava(sessao_db)
    meio = sessao_db.query(Auditoria).order_by(Auditoria.id).all()[2]
    sessao_db.execute(text("DELETE FROM auditoria WHERE id = :i"), {"i": meio.id})
    sessao_db.commit()
    r = service.verificar_trilha(sessao_db)
    assert not r["ok"] and "removida" in r["quebra"]["motivo"]


def test_apagar_o_comeco_da_trilha_tambem_e_detectado(sessao_db):
    _grava(sessao_db)
    primeiro = sessao_db.query(Auditoria).order_by(Auditoria.id).first()
    sessao_db.execute(text("DELETE FROM auditoria WHERE id = :i"), {"i": primeiro.id})
    sessao_db.commit()
    assert "não começa" in service.verificar_trilha(sessao_db)["quebra"]["motivo"]


def test_quem_edita_nao_consegue_refazer_o_hash_sem_a_chave(sessao_db):
    _grava(sessao_db, 3)
    alvo = sessao_db.query(Auditoria).order_by(Auditoria.id).all()[1]
    # tenta "consertar" o hash com uma chave que não é a do sistema
    alvo.acao = "forjada"
    alvo.hash_registro = service._hash_da_linha(alvo.hash_anterior, alvo, b"x" * 32)
    sessao_db.commit()
    assert not service.verificar_trilha(sessao_db)["ok"]


def test_registros_antigos_sem_hash_ficam_fora_da_cadeia(sessao_db):
    sessao_db.add(Auditoria(acao="antiga", username="x", sucesso=True))
    sessao_db.commit()
    _grava(sessao_db, 2)
    r = service.verificar_trilha(sessao_db)
    assert r["ok"] and r["registros_anteriores_a_cadeia"] == 1 and r["registros_na_cadeia"] == 2


def test_limite_conhecido_apagar_so_o_fim_nao_quebra_mas_muda_o_ultimo_hash(sessao_db):
    _grava(sessao_db)
    antes = service.verificar_trilha(sessao_db)
    ultimo = sessao_db.query(Auditoria).order_by(Auditoria.id.desc()).first()
    sessao_db.execute(text("DELETE FROM auditoria WHERE id = :i"), {"i": ultimo.id})
    sessao_db.commit()
    depois = service.verificar_trilha(sessao_db)
    assert depois["ok"] and depois["ultimo_hash"] != antes["ultimo_hash"]  # por isso o ultimo_hash deve ser guardado fora


def test_cadeia_sobrevive_a_rotacao_de_chave(chaves, sessao_db):
    antiga = config.MFA_CHAVE_ENV
    _grava(sessao_db, 3)
    chaves(_chave_nova(), antiga)
    _grava(sessao_db, 2)  # estes usam a chave nova
    assert service.verificar_trilha(sessao_db)["ok"]


def test_endpoint_de_integridade_e_so_do_admin(cliente, sessao_db):
    entrar_como(cliente, sessao_db, "analista")
    assert cliente.get("/auditoria/integridade").status_code == 403


def test_endpoint_de_integridade_do_admin(cliente, sessao_db):
    entrar_como(cliente, sessao_db, "admin")
    r = cliente.get("/auditoria/integridade").json()
    assert r["ok"] and r["registros_na_cadeia"] >= 1


# ============================================================ esteganografia
def _imagem(w=400, h=300, semente=1):
    rng = np.random.default_rng(semente)
    return Image.fromarray(rng.integers(0, 256, (h, w, 3), dtype=np.uint8), "RGB")


def test_marca_dagua_ida_e_volta():
    dados = estego.criar_dados(7, "ana", "real")
    png = estego.embutir(_imagem(), dados)
    assert estego.ler_marca(png) == dados


def test_marca_e_invisivel_no_maximo_1_de_255_por_canal():
    original = _imagem()
    marcada = Image.open(io.BytesIO(estego.embutir(original, estego.criar_dados(1, "x", "real"))))
    diff = np.abs(np.array(original, dtype=int) - np.array(marcada.convert("RGB"), dtype=int))
    assert diff.max() <= 1 and diff.mean() < 0.01


def test_imagem_sem_marca_ou_arquivo_qualquer_devolve_none():
    buf = io.BytesIO()
    _imagem().save(buf, "PNG")
    assert estego.ler_marca(buf.getvalue()) is None
    assert estego.ler_marca(b"isto nao e uma imagem") is None
    assert estego.ler_marca(b"") is None


def test_recompressao_jpeg_destroi_a_marca_limite_documentado():
    png = estego.embutir(_imagem(), estego.criar_dados(1, "x", "real"))
    jpg = io.BytesIO()
    Image.open(io.BytesIO(png)).convert("RGB").save(jpg, "JPEG", quality=95)
    assert estego.ler_marca(jpg.getvalue()) is None


def test_marca_adulterada_e_recusada():
    png = estego.embutir(_imagem(), estego.criar_dados(1, "x", "real"))
    img = np.array(Image.open(io.BytesIO(png)).convert("RGB"))
    ruido = np.random.default_rng(9).random(img.shape) < 0.10
    img = img ^ ruido.astype(np.uint8)  # vira o LSB de 10% das posições
    buf = io.BytesIO()
    Image.fromarray(img, "RGB").save(buf, "PNG")
    assert estego.ler_marca(buf.getvalue()) is None  # a autenticação do Fernet barra


def test_outra_chave_nao_le_nem_forja(chaves):
    png = estego.embutir(_imagem(), estego.criar_dados(1, "x", "real"))
    chaves(_chave_nova())
    assert estego.ler_marca(png) is None


def test_imagem_pequena_demais_levanta_erro():
    with pytest.raises(ValueError):
        estego.embutir(_imagem(20, 20), estego.criar_dados(1, "x", "real"))


def test_nao_aceita_arquivo_que_nao_seja_png():
    buf = io.BytesIO()
    _imagem().save(buf, "BMP")
    assert estego.ler_marca(buf.getvalue()) is None


def test_exportar_relatorio_gera_png_marcado_e_registra_na_auditoria(cliente, sessao_db):
    usuario, h = entrar_como(cliente, sessao_db, "gestor")
    r = cliente.get("/dashboard/exportar-relatorio.png")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert "attachment" in r.headers["content-disposition"]
    marca = estego.ler_marca(r.content)
    assert marca["u"] == usuario.id and marca["n"] == "u_gestor" and marca["b"] == "real"
    registro = sessao_db.query(Auditoria).filter_by(acao="relatorio_exportado").one()
    assert registro.entidade_id == marca["id"]


def test_exportar_exige_login(cliente):
    assert cliente.get("/dashboard/exportar-relatorio.png").status_code == 401


def test_admin_descobre_quem_exportou_pela_marca(cliente, sessao_db):
    from fastapi.testclient import TestClient

    from main import app

    gestor = TestClient(app)
    entrar_como(gestor, sessao_db, "gestor")
    png = gestor.get("/dashboard/exportar-relatorio.png").content

    _, h = entrar_como(cliente, sessao_db, "admin")
    r = cliente.post("/auditoria/verificar-marca", files={"arquivo": ("vazado.png", png, "image/png")}, headers=h)
    corpo = r.json()
    assert r.status_code == 200 and corpo["encontrada"] and corpo["dados"]["n"] == "u_gestor"
    assert corpo["registrada_na_auditoria"] is True


def test_verificar_marca_de_arquivo_sem_marca_e_so_do_admin(cliente, sessao_db):
    _, h = entrar_como(cliente, sessao_db, "admin")
    buf = io.BytesIO()
    _imagem().save(buf, "PNG")
    r = cliente.post("/auditoria/verificar-marca", files={"arquivo": ("x.png", buf.getvalue(), "image/png")}, headers=h)
    assert r.json() == {"encontrada": False, "dados": None, "registrada_na_auditoria": None}

    outro, h2 = entrar_como(cliente, sessao_db, "analista", username="outro")
    assert cliente.post("/auditoria/verificar-marca", files={"arquivo": ("x.png", b"x", "image/png")}, headers=h2).status_code == 403


# ============================================================ reautenticação (step-up)
def _usuario_novo(h):
    return {"username": "novo.user", "nome": "Novo", "papel": "gestor"}


def test_acao_critica_logo_apos_o_login_passa(cliente, sessao_db):
    _, h = entrar_como(cliente, sessao_db, "admin")
    assert cliente.post("/usuarios", json=_usuario_novo(h), headers=h).status_code == 201


def test_acao_critica_com_confirmacao_antiga_pede_o_codigo_de_novo(cliente, sessao_db):
    _, h = entrar_como(cliente, sessao_db, "admin")
    sessao_db.query(Sessao).update({Sessao.mfa_confirmado_em: agora_utc() - timedelta(minutes=config.MFA_REAUTENTICAR_MIN + 1)})
    sessao_db.commit()
    r = cliente.post("/usuarios", json=_usuario_novo(h), headers=h)
    assert r.status_code == 403 and r.json()["detail"].startswith("Reautenticação")
    assert sessao_db.query(Usuario).filter_by(username="novo.user").count() == 0  # nada foi criado


def test_reautenticar_com_codigo_novo_libera_a_acao(cliente, sessao_db):
    _, h = entrar_como(cliente, sessao_db, "admin")
    sessao_db.query(Sessao).update({Sessao.mfa_confirmado_em: None})
    sessao_db.commit()
    assert cliente.post("/usuarios", json=_usuario_novo(h), headers=h).status_code == 403

    segredo = _SEGREDOS_MFA["u_admin"]
    codigo = mfa.codigo_totp(segredo, mfa.passo_atual() + 1)  # passo seguinte: o do login não pode repetir
    r = cliente.post("/auth/mfa/reautenticar", json={"codigo": codigo}, headers=h)
    assert r.status_code == 200 and r.json()["valido_por_minutos"] == config.MFA_REAUTENTICAR_MIN
    assert cliente.post("/usuarios", json=_usuario_novo(h), headers=h).status_code == 201
    assert "mfa_reautenticado" in [a.acao for a in sessao_db.query(Auditoria).all()]


def test_reautenticar_com_codigo_errado_ou_repetido_falha(cliente, sessao_db):
    _, h = entrar_como(cliente, sessao_db, "admin")
    assert cliente.post("/auth/mfa/reautenticar", json={"codigo": "000000"}, headers=h).status_code == 401
    u = sessao_db.query(Usuario).one()
    repetido = mfa.codigo_totp(_SEGREDOS_MFA["u_admin"], u.mfa_ultimo_passo)
    assert cliente.post("/auth/mfa/reautenticar", json={"codigo": repetido}, headers=h).status_code == 401  # anti-replay


def test_so_as_acoes_criticas_pedem_reautenticacao(cliente, sessao_db):
    _, h = entrar_como(cliente, sessao_db, "admin")
    sessao_db.query(Sessao).update({Sessao.mfa_confirmado_em: None})
    sessao_db.commit()
    assert cliente.get("/usuarios").status_code == 200  # leitura segue livre
    assert cliente.get("/auditoria").status_code == 200
    for rota in ("/usuarios/1/redefinir-senha", "/usuarios/1/redefinir-mfa", "/usuarios/1/desbloquear"):
        r = cliente.post(rota, headers=h)
        assert r.status_code == 403 and r.json()["detail"].startswith("Reautenticação"), rota
    assert cliente.patch("/usuarios/1", json={"nome": "Y"}, headers=h).status_code == 403


def test_reautenticacao_nao_vale_pra_quem_nao_tem_permissao(cliente, sessao_db):
    _, h = entrar_como(cliente, sessao_db, "gestor")
    r = cliente.post("/usuarios", json=_usuario_novo(h), headers=h)
    assert r.status_code == 403 and not r.json()["detail"].startswith("Reautenticação")  # falta de permissão, não de step-up
