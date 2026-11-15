"""Conexão com o banco (SQLite pro MVP/dev) e dependência get_db usada por todos os módulos.

Nenhum módulo deve importar SQLAlchemy/engine diretamente por fora daqui — é o único
ponto de acesso "cru" ao banco, pra manter a regra de que módulos só se falam por
função/endpoint bem definido.

O banco continua sendo o `ovitrampas.db` de sempre (mesmos dados, mesmas tabelas): as
novas funcionalidades (usuários, sessões, auditoria, novos ciclos) só ADICIONAM tabelas
a ele via `create_all`, nunca recriam nem alteram as existentes. `OVITRAMPAS_DB_URL`
permite apontar pra outro banco (ex.: PostgreSQL em produção, ou SQLite em memória nos
testes) sem mexer no código.
"""
import os

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base
from sqlalchemy.pool import StaticPool

DATABASE_URL = os.getenv("OVITRAMPAS_DB_URL", "sqlite:///./ovitrampas.db")

_args = {}
_kwargs = {}
if DATABASE_URL.startswith("sqlite"):
    _args["check_same_thread"] = False
    if DATABASE_URL in ("sqlite://", "sqlite:///:memory:"):
        # banco em memória só existe dentro de UMA conexão -- compartilha entre threads.
        _kwargs["poolclass"] = StaticPool

engine = create_engine(DATABASE_URL, connect_args=_args, **_kwargs)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
