"""Ajustes de schema para bancos que JÁ existiam.

`Base.metadata.create_all` só cria o que falta (tabelas inteiras); não acrescenta índice nem
restrição a tabela antiga. Como o projeto não usa uma ferramenta de migração (Alembic) nesta
fase, os ajustes pequenos e idempotentes ficam aqui e rodam a cada inicialização.
Cada um é seguro de repetir e, se não puder ser aplicado (ex.: já há dado que viola a
regra), só avisa -- nunca derruba o sistema nem apaga dado.
"""
import logging

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError

log = logging.getLogger("uvicorn.error")

AJUSTES = [
    (
        "índice único de coleta por armadilha/ciclo",
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_coletas_armadilha_ciclo ON coletas (armadilha_id, ciclo_id)",
    ),
]


# (tabela, coluna, definição). SQLite não tem "ADD COLUMN IF NOT EXISTS": confere antes.
COLUNAS_NOVAS = [
    ("usuarios", "mfa_ativo", "BOOLEAN NOT NULL DEFAULT 0"),
    ("usuarios", "mfa_segredo", "TEXT"),
    ("usuarios", "mfa_ultimo_passo", "INTEGER NOT NULL DEFAULT 0"),
    ("sessoes", "mfa_ok", "BOOLEAN NOT NULL DEFAULT 0"),
    ("risco_bairro", "prob_alto", "FLOAT"),
    ("sessoes", "base", "VARCHAR(12) NOT NULL DEFAULT 'real'"),
    ("sessoes", "mfa_confirmado_em", "DATETIME"),
    ("auditoria", "hash_anterior", "VARCHAR(64)"),
    ("auditoria", "hash_registro", "VARCHAR(64)"),
]


def _acrescentar_colunas(engine: Engine) -> None:
    for tabela, coluna, definicao in COLUNAS_NOVAS:
        try:
            with engine.begin() as conexao:
                existentes = {linha[1] for linha in conexao.execute(text(f"PRAGMA table_info({tabela})"))}
                if existentes and coluna not in existentes:
                    conexao.execute(text(f"ALTER TABLE {tabela} ADD COLUMN {coluna} {definicao}"))
        except DBAPIError as exc:
            log.warning("Não acrescentei a coluna %s.%s (%s).", tabela, coluna, exc.orig)


def aplicar_ajustes_de_schema(engine: Engine) -> None:
    _acrescentar_colunas(engine)
    for descricao, sql in AJUSTES:
        try:
            with engine.begin() as conexao:
                conexao.execute(text(sql))
        except DBAPIError as exc:
            log.warning("Não apliquei o ajuste '%s' (%s). Corrija os dados duplicados e reinicie.", descricao, exc.orig)

