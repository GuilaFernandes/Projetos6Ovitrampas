"""Banco SQLite em memória, isolado do ovitrampas.db real -- cada teste começa
do zero, sem depender do dado sintético do db/seed.py."""
import os

# ANTES de qualquer import do app: os testes nunca podem encostar no banco real, e o
# Argon2 precisa ser barato aqui (em produção os parâmetros são os fortes de seguranca/config.py).
os.environ["OVITRAMPAS_DB_URL"] = "sqlite://"
os.environ["OVITRAMPAS_DB_SINTETICO_URL"] = "sqlite://"  # a base sintética dos testes também é só memória
os.environ["OVITRAMPAS_ARGON2_TIME"] = "1"
os.environ["OVITRAMPAS_ARGON2_MEM_KIB"] = "1024"
os.environ["OVITRAMPAS_ARGON2_PARALELISMO"] = "1"
# Chave fixa só dos testes (os segredos TOTP de teste vivem no banco em memória).
os.environ["OVITRAMPAS_MFA_KEY"] = "ZmVjaGF2ZS1kZS10ZXN0ZS1vdml0cmFtcGFzLTAwMDA="
for _nome in ("OVITRAMPAS_DOCS", "OVITRAMPAS_HTTPS", "OVITRAMPAS_TRUST_PROXY"):
    os.environ.pop(_nome, None)

from datetime import date, timedelta  # noqa: E402

import pytest  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from coleta import models as coleta_models  # noqa: E402
from shared.database import Base  # noqa: E402


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def criar_bairro(db, nome="Bairro Teste", distrito_nome="Distrito Teste"):
    distrito = db.query(coleta_models.Distrito).filter_by(nome=distrito_nome).first()
    if distrito is None:
        distrito = coleta_models.Distrito(nome=distrito_nome)
        db.add(distrito)
        db.flush()
    bairro = coleta_models.Bairro(nome=nome, distrito_id=distrito.id)
    db.add(bairro)
    db.flush()
    armadilha = coleta_models.Armadilha(codigo=f"{nome}-ARM1", bairro_id=bairro.id)
    db.add(armadilha)
    db.flush()
    return bairro, armadilha


def criar_ciclo(db, numero):
    inicio = date(2026, 1, 1) + timedelta(days=15 * (numero - 1))
    ciclo = coleta_models.Ciclo(numero=numero, data_inicio=inicio, data_fim=inicio + timedelta(days=14))
    db.add(ciclo)
    db.flush()
    return ciclo


def registrar_contagem(db, armadilha, ciclo, contagem):
    db.add(
        coleta_models.Coleta(
            armadilha_id=armadilha.id,
            ciclo_id=ciclo.id,
            contagem_ovos=contagem,
        )
    )
    db.flush()


# ----------------------------------------------------------------------------------
# Testes de API (HTTP): usam o banco em memória COMPARTILHADO do próprio app
# ----------------------------------------------------------------------------------
@pytest.fixture()
def app_db():
    """Zera o banco do app (em memória) e os limitadores de taxa antes de cada teste."""
    import seguranca.models  # noqa: F401  (registra as tabelas)
    import previsao.models  # noqa: F401
    from seguranca import service
    from shared.database import engine

    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    service.limitador_login_ip.zerar()
    service.limitador_escrita_pesada.zerar()
    service.limitador_mfa.zerar()
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def sessao_db(app_db):
    from shared.database import SessionLocal

    s = SessionLocal()
    try:
        yield s
    finally:
        s.close()


@pytest.fixture()
def cliente(app_db):
    from fastapi.testclient import TestClient

    from main import app

    return TestClient(app)  # sem `with`: não dispara o lifespan (agendador semanal)
