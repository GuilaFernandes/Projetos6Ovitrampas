"""Base sintética: o gerador (padrão copiado dos bairros completos, nada real alterado) e a troca de
base na tela (só admin, por sessão, com a trilha de auditoria sempre no banco real)."""
import hashlib
import importlib.util
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from coleta import models as coleta_models
from previsao import models as previsao_models
from seguranca.models import Auditoria
from shared import database
from shared.database import Base
from tests.helpers import entrar_como

# o gerador é um script (fora dos pacotes): carrega pelo caminho
_spec = importlib.util.spec_from_file_location("gerar_base_sintetica", Path(__file__).resolve().parent.parent / "scripts" / "gerar_base_sintetica.py")
gerador = importlib.util.module_from_spec(_spec)
sys.modules["gerar_base_sintetica"] = gerador
_spec.loader.exec_module(gerador)


# ======================================================================== gerador
def _banco_de_origem(caminho: Path, n_ref=4, n_curtos=3, n_ciclos=14):
    """Banco 'real' de brinquedo: n_ref bairros com todos os ciclos, n_curtos só com o último, e um
    ciclo extra (parcial) em que só um bairro tem coleta."""
    engine = create_engine(f"sqlite:///{caminho.as_posix()}")
    tabelas = [t for n, t in Base.metadata.tables.items() if n in ("distritos", "bairros", "armadilhas", "ciclos", "coletas", "usuarios")]
    Base.metadata.create_all(bind=engine, tables=tabelas)
    db = sessionmaker(bind=engine)()
    rng = np.random.default_rng(5)
    d = coleta_models.Distrito(nome="DS1")
    db.add(d)
    db.flush()
    ciclos = []
    for n in range(1, n_ciclos + 2):  # o último é o ciclo "parcial"
        ini = date(2020, 1, 1) + timedelta(days=15 * (n - 1))
        c = coleta_models.Ciclo(numero=n, data_inicio=ini, data_fim=ini + timedelta(days=14))
        db.add(c)
        ciclos.append(c)
    db.flush()
    for b in range(n_ref + n_curtos):
        bairro = coleta_models.Bairro(nome=f"B{b}", distrito_id=d.id)
        db.add(bairro)
        db.flush()
        arms = []
        for k in range(6):
            a = coleta_models.Armadilha(codigo=f"B{b}-A{k}", bairro_id=bairro.id)
            db.add(a)
            arms.append(a)
        db.flush()
        meses = ciclos[:n_ciclos] if b < n_ref else [ciclos[n_ciclos - 1]]
        for c in meses:
            for a in arms:
                db.add(coleta_models.Coleta(armadilha_id=a.id, ciclo_id=c.id, contagem_ovos=int(rng.gamma(4, 20 + 10 * b))))
    # ciclo parcial: só o bairro 0 foi monitorado
    for a in db.query(coleta_models.Armadilha).filter(coleta_models.Armadilha.bairro_id == 1).all():
        db.add(coleta_models.Coleta(armadilha_id=a.id, ciclo_id=ciclos[-1].id, contagem_ovos=50))
    db.execute(text("INSERT INTO usuarios (username, nome, senha_hash, papel, ativo, troca_senha_obrigatoria, falhas_login, criado_em, mfa_ativo, mfa_ultimo_passo) "
                    "VALUES ('x','X','h','admin',1,0,0,'2020-01-01',0,0)"))
    db.commit()
    db.close()
    engine.dispose()
    return caminho


def _gerar(tmp_path, semente=11, **kw):
    origem = _banco_de_origem(tmp_path / "real.db", **kw)
    destino = tmp_path / f"sint_{semente}.db"
    gerador.copiar_banco(origem, destino)
    con = sqlite3.connect(destino)
    ciclos, armadilhas, coletas = gerador._carregar(con)
    padrao = gerador.estimar_padrao(ciclos, armadilhas, coletas)
    linhas = gerador.gerar_linhas(ciclos, armadilhas, coletas, padrao, semente)
    gerador.gravar(con, linhas, padrao, semente, origem)
    gerador.tirar_credenciais_e_calculos(con)
    return origem, destino, con, padrao, linhas


def test_gerador_nao_altera_o_banco_de_origem(tmp_path):
    origem = _banco_de_origem(tmp_path / "real.db")
    antes = hashlib.sha256(origem.read_bytes()).hexdigest()
    destino = tmp_path / "sint.db"
    gerador.copiar_banco(origem, destino)
    con = sqlite3.connect(destino)
    ciclos, armadilhas, coletas = gerador._carregar(con)
    padrao = gerador.estimar_padrao(ciclos, armadilhas, coletas)
    gerador.gravar(con, gerador.gerar_linhas(ciclos, armadilhas, coletas, padrao, 1), padrao, 1, origem)
    gerador.tirar_credenciais_e_calculos(con)
    con.close()
    assert hashlib.sha256(origem.read_bytes()).hexdigest() == antes


def test_gerador_acha_os_bairros_de_referencia_e_ignora_o_ciclo_parcial(tmp_path):
    _, _, con, padrao, _ = _gerar(tmp_path)
    assert len(padrao["bairros_de_referencia"]) == 4
    assert len(padrao["ciclos_de_referencia"]) == 14  # o ciclo parcial (15º) não serve de referência
    assert 0 <= padrao["phi_ar1"] <= 0.9 and padrao["sigma_proprio"] > 0 and 0.5 <= padrao["fracao_coletada"] <= 1


def test_bairros_curtos_ganham_historico_e_o_real_fica_intacto(tmp_path):
    origem, destino, con, _, linhas = _gerar(tmp_path)
    por_bairro = dict(con.execute(
        "SELECT a.bairro_id, COUNT(DISTINCT c.ciclo_id) FROM coletas c JOIN armadilhas a ON a.id = c.armadilha_id GROUP BY 1"
    ).fetchall())
    curtos = [b for b, n in por_bairro.items() if b > 4]  # bairros 5, 6, 7 (ids a partir de 1)
    assert curtos and all(por_bairro[b] == 14 for b in curtos)  # agora têm os 14 ciclos de referência
    # tudo que existia no original continua igual na cópia
    src = sqlite3.connect(origem)
    reais = src.execute("SELECT armadilha_id, ciclo_id, contagem_ovos FROM coletas").fetchall()
    for a, c, n in reais:
        assert con.execute("SELECT contagem_ovos FROM coletas WHERE armadilha_id=? AND ciclo_id=?", (a, c)).fetchone()[0] == n
    assert con.execute("SELECT COUNT(*) FROM coletas").fetchone()[0] == len(reais) + len(linhas)


def test_toda_linha_inventada_e_marcada_e_a_base_se_declara_sintetica(tmp_path):
    _, _, con, _, linhas = _gerar(tmp_path)
    assert con.execute("SELECT COUNT(*) FROM coletas_sinteticas").fetchone()[0] == len(linhas) > 0
    meta = dict(con.execute("SELECT chave, valor FROM meta_base").fetchall())
    assert meta["sintetica"] == "1" and meta["semente"] == "11" and int(meta["linhas_inventadas"]) == len(linhas)
    assert "Não representam medições reais" in meta["aviso"]


def test_nenhuma_credencial_vai_para_a_base_sintetica(tmp_path):
    _, _, con, _, _ = _gerar(tmp_path)
    tabelas = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert not tabelas & {"usuarios", "sessoes", "auditoria", "codigos_recuperacao"}


def test_mesma_semente_mesmo_resultado_e_outra_semente_resultado_diferente(tmp_path):
    (tmp_path / "a").mkdir(); (tmp_path / "b").mkdir(); (tmp_path / "c").mkdir()
    _, _, _, _, l1 = _gerar(tmp_path / "a", semente=3)
    _, _, _, _, l2 = _gerar(tmp_path / "b", semente=3)
    _, _, _, _, l3 = _gerar(tmp_path / "c", semente=4)
    assert l1 == l2 and l1 != l3


def test_contagens_inventadas_sao_inteiros_nao_negativos(tmp_path):
    _, _, _, _, linhas = _gerar(tmp_path)
    assert all(isinstance(n, int) and n >= 0 for _, _, n in linhas)


def test_sem_bairros_completos_suficientes_o_gerador_recusa(tmp_path):
    origem = _banco_de_origem(tmp_path / "real.db", n_ref=2)
    con = sqlite3.connect(origem)
    ciclos, armadilhas, coletas = gerador._carregar(con)
    with pytest.raises(SystemExit):
        gerador.estimar_padrao(ciclos, armadilhas, coletas)


# ======================================================================== troca de base na tela
@pytest.fixture()
def base_sintetica(app_db):
    """Base sintética em memória, com um bairro que só existe nela (pra provar que os dados se separam)."""
    tabelas = [t for n, t in Base.metadata.tables.items() if n in ("distritos", "bairros", "armadilhas", "ciclos", "coletas", "risco_bairro", "alertas")]
    Base.metadata.create_all(bind=database.engine_sintetico, tables=tabelas)
    with database.engine_sintetico.begin() as con:
        con.execute(text("CREATE TABLE IF NOT EXISTS meta_base (chave TEXT PRIMARY KEY, valor TEXT NOT NULL)"))
        con.execute(text("INSERT OR REPLACE INTO meta_base VALUES ('sintetica', '1')"))
    s = database.SessionSintetica()
    d = coleta_models.Distrito(nome="DS-SINT")
    s.add(d)
    s.flush()
    s.add(coleta_models.Bairro(nome="SO-NA-SINTETICA", distrito_id=d.id))
    s.commit()
    s.close()
    yield
    Base.metadata.drop_all(bind=database.engine_sintetico, tables=tabelas)
    with database.engine_sintetico.begin() as con:
        con.execute(text("DROP TABLE IF EXISTS meta_base"))


def _bairros(cliente):
    return [b["nome"] for b in cliente.get("/coleta/bairros").json()]


def test_sem_base_sintetica_gerada_so_a_real_aparece_e_trocar_da_409(cliente, sessao_db):
    _, h = entrar_como(cliente, sessao_db, "admin")
    me = cliente.get("/auth/me").json()
    assert me["bases_disponiveis"] == ["real"] and me["base_ativa"] == "real"
    assert cliente.post("/auth/base", json={"base": "sintetica"}, headers=h).status_code == 409


def test_admin_alterna_e_os_dados_vem_de_cada_base(cliente, sessao_db, base_sintetica):
    d = coleta_models.Distrito(nome="DS-REAL")
    sessao_db.add(d)
    sessao_db.flush()
    sessao_db.add(coleta_models.Bairro(nome="SO-NA-REAL", distrito_id=d.id))
    sessao_db.commit()
    _, h = entrar_como(cliente, sessao_db, "admin")

    assert cliente.get("/auth/me").json()["bases_disponiveis"] == ["real", "sintetica"]
    assert _bairros(cliente) == ["SO-NA-REAL"]
    r = cliente.post("/auth/base", json={"base": "sintetica"}, headers=h)
    assert r.status_code == 200 and r.json()["base_ativa"] == "sintetica"
    assert _bairros(cliente) == ["SO-NA-SINTETICA"]
    assert cliente.post("/auth/base", json={"base": "real"}, headers=h).json()["base_ativa"] == "real"
    assert _bairros(cliente) == ["SO-NA-REAL"]


def test_escrever_na_sintetica_nao_toca_a_real(cliente, sessao_db, base_sintetica):
    _, h = entrar_como(cliente, sessao_db, "admin")
    cliente.post("/auth/base", json={"base": "sintetica"}, headers=h)
    r = cliente.post("/coleta/ciclos", json={"data_inicio": "2030-01-01", "data_fim": "2030-01-15"}, headers=h)
    assert r.status_code == 201
    assert sessao_db.query(coleta_models.Ciclo).count() == 0  # a real continua sem esse ciclo
    s = database.SessionSintetica()
    assert s.query(coleta_models.Ciclo).count() == 1
    s.close()


def test_so_admin_troca_de_base(cliente, sessao_db, base_sintetica):
    for papel in ("analista", "gestor", "agente", "supervisor"):
        _, h = entrar_como(cliente, sessao_db, papel, username=f"u_{papel}")
        assert cliente.post("/auth/base", json={"base": "sintetica"}, headers=h).status_code == 403
        assert cliente.get("/auth/me").json()["bases_disponiveis"] == ["real"]


def test_quem_nao_e_admin_nunca_enxerga_a_sintetica_mesmo_com_a_sessao_marcada(cliente, sessao_db, base_sintetica):
    """Falha pro lado seguro: se a marca 'sintetica' aparecer numa sessão de não-admin, vale a real."""
    from seguranca.models import Sessao

    entrar_como(cliente, sessao_db, "gestor")
    sessao_db.query(Sessao).update({Sessao.base: "sintetica"})
    sessao_db.commit()
    assert cliente.get("/auth/me").json()["base_ativa"] == "real"
    assert "SO-NA-SINTETICA" not in _bairros(cliente)


def test_cada_sessao_tem_a_sua_base(cliente, sessao_db, base_sintetica):
    from fastapi.testclient import TestClient

    from main import app

    _, h = entrar_como(cliente, sessao_db, "admin", username="chefe1")
    outro = TestClient(app)
    entrar_como(outro, sessao_db, "admin", username="chefe2")
    cliente.post("/auth/base", json={"base": "sintetica"}, headers=h)
    assert cliente.get("/auth/me").json()["base_ativa"] == "sintetica"
    assert outro.get("/auth/me").json()["base_ativa"] == "real"


def test_base_invalida_e_recusada(cliente, sessao_db, base_sintetica):
    _, h = entrar_como(cliente, sessao_db, "admin")
    assert cliente.post("/auth/base", json={"base": "outra"}, headers=h).status_code == 422
    assert cliente.post("/auth/base", json={"base": "real", "extra": 1}, headers=h).status_code == 422


def test_troca_e_acoes_na_sintetica_ficam_na_auditoria_do_banco_real(cliente, sessao_db, base_sintetica):
    _, h = entrar_como(cliente, sessao_db, "admin")
    cliente.post("/auth/base", json={"base": "sintetica"}, headers=h)
    cliente.post("/coleta/ciclos", json={"data_inicio": "2030-01-01", "data_fim": "2030-01-15"}, headers=h)
    acoes = [(a.acao, a.detalhe) for a in sessao_db.query(Auditoria).all()]
    assert any(a == "base_alterada" and '"sintetica"' in (d or "") for a, d in acoes)
    assert any(a == "ciclo_criado" for a, _ in acoes)  # feito na sintética, registrado na trilha real


def test_tela_do_modelo_avisa_que_a_base_e_sintetica(cliente, sessao_db, base_sintetica):
    _, h = entrar_como(cliente, sessao_db, "admin")
    assert cliente.get("/dashboard/modelo-risco").json()["base"] == "real"
    cliente.post("/auth/base", json={"base": "sintetica"}, headers=h)
    corpo = cliente.get("/dashboard/modelo-risco").json()
    assert corpo["base"] == "sintetica" and any("BASE SINTÉTICA" in a for a in corpo["avisos"])


def test_login_sempre_comeca_na_base_real(cliente, sessao_db, base_sintetica):
    _, h = entrar_como(cliente, sessao_db, "admin")
    cliente.post("/auth/base", json={"base": "sintetica"}, headers=h)
    cliente.post("/auth/logout", headers=h)
    from tests.helpers import login

    login(cliente, "u_admin")
    assert cliente.get("/auth/me").json()["base_ativa"] == "real"
