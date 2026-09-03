"""Conexão com o banco (SQLite pro MVP/dev) e dependência get_db usada por todos os módulos.

Nenhum módulo deve importar SQLAlchemy/engine diretamente por fora daqui — é o único
ponto de acesso "cru" ao banco, pra manter a regra de que módulos só se falam por
função/endpoint bem definido.
"""
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

DATABASE_URL = "sqlite:///./ovitrampas.db"

engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
