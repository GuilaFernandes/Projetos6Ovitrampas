"""Camada HTTP: cabeçalhos de segurança, CSP compatível com o frontend, Swagger fechado,
limites de tamanho e validação de entrada (injeção, campos extras, faixas)."""
import re
from pathlib import Path

import pytest

from seguranca import config
from seguranca.middleware import CSP
from tests.conftest import criar_bairro, criar_ciclo
from tests.helpers import entrar_como

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"


# ---------------------------------------------------------------- cabeçalhos
@pytest.mark.parametrize("caminho", ["/", "/login.html", "/api", "/auth/me", "/coleta/bairros"])
def test_cabecalhos_de_seguranca_em_todas_as_respostas(cliente, caminho):
    r = cliente.get(caminho)  # (as de dados dão 401 aqui -- os cabeçalhos valem mesmo assim)
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert r.headers["cross-origin-opener-policy"] == "same-origin"
    assert "geolocation=()" in r.headers["permissions-policy"]
    assert r.headers["content-security-policy"] == CSP


def test_csp_nao_permite_script_inline_nem_origem_externa():
    diretivas = dict(d.strip().split(" ", 1) for d in CSP.split(";"))
    assert diretivas["script-src"] == "'self'"  # sem 'unsafe-inline' nem 'unsafe-eval'
    assert diretivas["style-src"] == "'self'"
    assert diretivas["default-src"] == "'self'"
    assert diretivas["frame-ancestors"] == "'none'" and diretivas["object-src"] == "'none'"
    assert diretivas["base-uri"] == "'none'" and diretivas["form-action"] == "'self'"
    assert "http" not in CSP  # nenhuma origem externa liberada


def test_sem_hsts_em_http_de_desenvolvimento(cliente):
    assert "strict-transport-security" not in cliente.get("/api").headers


def test_respostas_da_api_nunca_ficam_em_cache(cliente, sessao_db):
    entrar_como(cliente, sessao_db, "gestor")
    assert cliente.get("/coleta/bairros").headers["cache-control"] == "no-store"
    assert cliente.get("/auth/me").headers["cache-control"] == "no-store"


def test_arquivos_estaticos_revalidam_sempre(cliente):
    assert cliente.get("/").headers["cache-control"] == "no-cache"


def test_swagger_e_openapi_ficam_fechados_por_padrao(cliente):
    for caminho in ("/docs", "/redoc", "/openapi.json"):
        assert cliente.get(caminho).status_code == 404


def test_pagina_de_erro_nao_vaza_detalhe_interno(cliente):
    r = cliente.get("/rota-que-nao-existe")
    assert r.status_code == 404 and "Traceback" not in r.text and "sqlalchemy" not in r.text.lower()


# ---------------------------------------------------------------- frontend compatível com a CSP
@pytest.mark.parametrize("pagina", ["index.html", "login.html"])
def test_paginas_nao_tem_script_nem_estilo_inline_nem_handlers_de_evento(pagina):
    html = (FRONTEND / pagina).read_text(encoding="utf-8")
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html), "script inline seria bloqueado pela CSP"
    assert "<style" not in html, "<style> inline seria bloqueado pela CSP"
    assert not re.search(r"\son[a-z]+\s*=", html, re.I), "handler inline (onclick=...) seria bloqueado pela CSP"
    assert "javascript:" not in html.lower()


def test_scripts_do_frontend_nao_usam_eval_nem_document_write():
    for arquivo in FRONTEND.glob("*.js"):
        codigo = arquivo.read_text(encoding="utf-8")
        assert not re.search(r"\beval\s*\(|new Function\s*\(|document\.write\s*\(", codigo), arquivo.name


# ---------------------------------------------------------------- limites e validação
def test_corpo_json_gigante_e_barrado_antes_da_autenticacao(cliente):
    r = cliente.post("/auth/login", content=b"x" * (config.JSON_MAX_BYTES + 1), headers={"Content-Type": "application/json"})
    assert r.status_code == 413 and r.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize(
    "corpo",
    [
        {"armadilha_codigo": "X1", "ciclo_numero": 1, "contagem_ovos": -1},  # negativo
        {"armadilha_codigo": "X1", "ciclo_numero": 1, "contagem_ovos": 10**9},  # absurdo
        {"armadilha_codigo": "X1", "ciclo_numero": 0, "contagem_ovos": 1},
        {"armadilha_codigo": "X1", "ciclo_numero": 1, "contagem_ovos": "5; DROP TABLE coletas"},
        {"armadilha_codigo": "X1' OR '1'='1", "ciclo_numero": 1, "contagem_ovos": 1},  # injeção de SQL no código
        {"armadilha_codigo": "=cmd|' /C calc'!A0", "ciclo_numero": 1, "contagem_ovos": 1},  # injeção de fórmula
        {"armadilha_codigo": "<script>alert(1)</script>", "ciclo_numero": 1, "contagem_ovos": 1},
        {"armadilha_codigo": "A" * 61, "ciclo_numero": 1, "contagem_ovos": 1},
        {"armadilha_codigo": "", "ciclo_numero": 1, "contagem_ovos": 1},
        {"armadilha_codigo": "X1", "ciclo_numero": 1, "contagem_ovos": 1, "contagem_ovos_extra": 1},  # campo extra
        {"armadilha_codigo": "X1", "ciclo_numero": 1},  # faltando campo
    ],
)
def test_registro_de_coleta_valida_a_entrada(cliente, sessao_db, corpo):
    _, h = entrar_como(cliente, sessao_db, "agente")
    assert cliente.post("/coleta/registros", headers=h, json=corpo).status_code == 422


def test_registro_de_coleta_valido_funciona_e_e_auditado(cliente, sessao_db):
    from seguranca.models import Auditoria

    bairro, armadilha = criar_bairro(sessao_db)
    criar_ciclo(sessao_db, 1)
    sessao_db.commit()
    _, h = entrar_como(cliente, sessao_db, "agente")
    r = cliente.post("/coleta/registros", headers=h, json={"armadilha_codigo": armadilha.codigo, "ciclo_numero": 1, "contagem_ovos": 12})
    assert r.status_code == 200 and r.json()["contagem_ovos"] == 12
    assert sessao_db.query(Auditoria).filter_by(acao="coleta_registrada").count() == 1


@pytest.mark.parametrize("caminho", ["/dashboard/historico-bairro?bairro_id=1;DROP TABLE bairros", "/dashboard/serie-historica?distrito_id=abc", "/dashboard/contagem-por-bairro?ciclo_numero=1%27"])
def test_parametros_de_consulta_nao_inteiros_sao_422(cliente, sessao_db, caminho):
    entrar_como(cliente, sessao_db, "gestor")
    assert cliente.get(caminho).status_code == 422


def test_texto_com_sql_no_login_nao_quebra_nada(cliente, sessao_db):
    r = cliente.post("/auth/login", json={"username": "admin' --", "senha": "' OR '1'='1"})
    assert r.status_code == 401 and r.json() == {"detail": "Usuário ou senha inválidos."}
