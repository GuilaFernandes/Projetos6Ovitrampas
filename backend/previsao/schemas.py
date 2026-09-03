from datetime import datetime

from pydantic import BaseModel


class RiscoBairroOut(BaseModel):
    id: int
    bairro_id: int
    ciclo_id: int
    contagem_atual: int
    media_historica: float | None
    ciclos_considerados: int
    razao: float | None
    nivel_risco: str
    calculado_em: datetime

    class Config:
        from_attributes = True


class AlertaOut(BaseModel):
    id: int
    bairro_id: int
    distrito_id: int
    ciclo_id: int
    contagem_atual: int
    media_historica: float
    razao: float
    status: str
    criado_em: datetime

    class Config:
        from_attributes = True
