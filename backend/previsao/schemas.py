from datetime import datetime

from previsao.models import NivelRisco, StatusAlerta
from shared.schemas import ORMSchema


class RiscoBairroOut(ORMSchema):
    id: int
    bairro_id: int
    ciclo_id: int
    contagem_atual: int
    media_historica: float | None
    ciclos_considerados: int
    razao: float | None
    nivel_risco: NivelRisco
    prob_alto: float | None = None
    calculado_em: datetime


class AlertaOut(ORMSchema):
    id: int
    bairro_id: int
    distrito_id: int
    ciclo_id: int
    contagem_atual: int
    media_historica: float
    razao: float
    status: StatusAlerta
    criado_em: datetime
