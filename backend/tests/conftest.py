"""Banco SQLite em memória, isolado do ovitrampas.db real -- cada teste começa
do zero, sem depender do dado sintético do db/seed.py."""
from datetime import date, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from coleta import models as coleta_models
from shared.database import Base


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
