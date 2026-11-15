from datetime import date
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from shared.schemas import ORMSchema

# Código da armadilha: letras/números/_/-/./espaço, começando por letra ou número (barra
# '=', '+', '@' no começo, que viram fórmula se alguém abrir isso numa planilha).
CodigoArmadilha = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=60, pattern=r"^[A-Za-z0-9][A-Za-z0-9_\-. ]*$"),
]


class _Entrada(BaseModel):
    """Corpo de entrada estrito: campo desconhecido é erro (nada de "mass assignment")."""

    model_config = ConfigDict(extra="forbid")


class ColetaCreate(_Entrada):
    armadilha_codigo: CodigoArmadilha
    ciclo_numero: int = Field(ge=1, le=100_000)
    contagem_ovos: int = Field(ge=0, le=100_000)


class CicloCreate(_Entrada):
    numero: int | None = Field(default=None, ge=1, le=100_000)  # vazio = próximo da fila
    data_inicio: date
    data_fim: date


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
