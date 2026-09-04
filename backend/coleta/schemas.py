from datetime import date

from pydantic import BaseModel, Field

from shared.schemas import ORMSchema


class ColetaCreate(BaseModel):
    armadilha_codigo: str
    ciclo_numero: int
    contagem_ovos: int = Field(ge=0)


class ColetaOut(ORMSchema):
    id: int
    armadilha_id: int
    ciclo_id: int
    contagem_ovos: int


class DistritoOut(ORMSchema):
    id: int
    nome: str


class BairroOut(ORMSchema):
    id: int
    nome: str
    distrito_id: int


class ArmadilhaOut(ORMSchema):
    id: int
    codigo: str
    bairro_id: int


class CicloOut(ORMSchema):
    id: int
    numero: int
    data_inicio: date
    data_fim: date
