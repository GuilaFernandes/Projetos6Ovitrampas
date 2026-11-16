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
    """Sessão do banco REAL. Usuários, sessões e auditoria moram sempre aqui."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# --------------------------------------------------------------------------------------
# Base SINTÉTICA (opcional): uma cópia à parte, com os ciclos que faltam preenchidos por
# um gerador (scripts/gerar_base_sintetica.py). Só administradores podem alternar pra ela, e
# a tela avisa o tempo todo. Os dados reais nunca são alterados por ela.
# --------------------------------------------------------------------------------------
SINTETICO_URL = os.getenv("OVITRAMPAS_DB_SINTETICO_URL", "sqlite:///./ovitrampas_sintetico.db")
_args_s, _kwargs_s = {}, {}
if SINTETICO_URL.startswith("sqlite"):
    _args_s["check_same_thread"] = False
    if SINTETICO_URL in ("sqlite://", "sqlite:///:memory:"):
        _kwargs_s["poolclass"] = StaticPool

engine_sintetico = create_engine(SINTETICO_URL, connect_args=_args_s, **_kwargs_s)
SessionSintetica = sessionmaker(autocommit=False, autoflush=False, bind=engine_sintetico)

BASES = ("real", "sintetica")


def _arquivo_sintetico_existe() -> bool:
    """Evita CRIAR um arquivo vazio: o SQLite cria o arquivo no primeiro acesso."""
    if not SINTETICO_URL.startswith("sqlite") or SINTETICO_URL in ("sqlite://", "sqlite:///:memory:"):
        return True
    caminho = SINTETICO_URL.removeprefix("sqlite:///")
    return os.path.exists(caminho)


def base_sintetica_disponivel() -> bool:
    """True se existe uma base sintética GERADA (com a marca `meta_base.sintetica = 1`)."""
    from sqlalchemy import text

    if not _arquivo_sintetico_existe():
        return False
    try:
        with engine_sintetico.connect() as conexao:
            return conexao.execute(text("SELECT valor FROM meta_base WHERE chave = 'sintetica'")).scalar() == "1"
    except Exception:  # noqa: BLE001  (arquivo sem a tabela = não é uma base gerada por nós)
        return False


def sessao_da_base(base: str):
    """Sessão do banco de DADOS (ovos, ciclos, risco) da base escolhida."""
    return SessionSintetica() if base == "sintetica" else SessionLocal()
