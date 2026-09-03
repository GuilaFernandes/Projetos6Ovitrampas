from datetime import date

from pydantic import BaseModel


class ColetaCreate(BaseModel):
    armadilha_codigo: str
    ciclo_numero: int
    contagem_ovos: int


class ColetaOut(BaseModel):
    id: int
    armadilha_id: int
    ciclo_id: int
    contagem_ovos: int

    class Config:
        from_attributes = True


class DistritoOut(BaseModel):
    id: int
    nome: str

    class Config:
        from_attributes = True


class BairroOut(BaseModel):
    id: int
    nome: str
    distrito_id: int

    class Config:
        from_attributes = True


class CicloOut(BaseModel):
    id: int
    numero: int
    data_inicio: date
    data_fim: date

    class Config:
        from_attributes = True
