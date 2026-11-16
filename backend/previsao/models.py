"""Resultado calculado do modelo de risco semanal + os alertas gerados a partir dele.

`previsao` NUNCA escreve nas tabelas de `coleta` (só lê, via coleta/service.py).
"""
from enum import Enum

from sqlalchemy import Column, DateTime, Float, ForeignKey, Integer, String
from sqlalchemy.sql import func

from shared.database import Base


class NivelRisco(str, Enum):
    INDISPONIVEL = "indisponivel"  # histórico insuficiente -- nunca inventar um número
    BAIXO = "baixo"
    MEDIO = "medio"
    ALTO = "alto"  # dispara alerta


class StatusAlerta(str, Enum):
    NOVO = "novo"
    VISTO = "visto"
    EM_ACAO = "em_acao"
    RESOLVIDO = "resolvido"


class RiscoBairro(Base):
    """Um "instantâneo" do risco de um bairro, calculado num momento (job semanal
    ou disparo manual via /previsao/recalcular). Fica guardado como histórico --
    não sobrescreve o cálculo anterior."""

    __tablename__ = "risco_bairro"

    id = Column(Integer, primary_key=True)
    bairro_id = Column(Integer, ForeignKey("bairros.id"), nullable=False)
    ciclo_id = Column(Integer, ForeignKey("ciclos.id"), nullable=False)
    contagem_atual = Column(Integer, nullable=False)
    media_historica = Column(Float, nullable=True)  # None = histórico insuficiente (cold start)
    ciclos_considerados = Column(Integer, nullable=False)
    razao = Column(Float, nullable=True)  # contagem_atual / media_historica
    nivel_risco = Column(String, nullable=False)  # previsto pelo modelo de ML pro PRÓXIMO ciclo
    prob_alto = Column(Float, nullable=True)  # chance (0–1) de risco alto segundo o modelo; None = indisponível
    calculado_em = Column(DateTime, server_default=func.now())


class Alerta(Base):
    """Gerado automaticamente quando um bairro fecha o cálculo com nivel_risco="alto".

    Canal do MVP: só dentro do próprio app (central de alertas no dashboard) --
    sem WhatsApp/e-mail nesta fase, ver README para o porquê."""

    __tablename__ = "alertas"

    id = Column(Integer, primary_key=True)
    bairro_id = Column(Integer, ForeignKey("bairros.id"), nullable=False)
    distrito_id = Column(Integer, ForeignKey("distritos.id"), nullable=False)
    ciclo_id = Column(Integer, ForeignKey("ciclos.id"), nullable=False)
    contagem_atual = Column(Integer, nullable=False)
    media_historica = Column(Float, nullable=False)
    razao = Column(Float, nullable=False)
    status = Column(String, nullable=False, default=StatusAlerta.NOVO)
    criado_em = Column(DateTime, server_default=func.now())
