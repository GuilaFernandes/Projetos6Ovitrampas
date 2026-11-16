from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# Todos os corpos de entrada rejeitam campo desconhecido (extra="forbid") e têm limites de tamanho.


class _Entrada(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class LoginIn(_Entrada):
    username: str = Field(min_length=1, max_length=40)
    senha: str = Field(min_length=1, max_length=128)


class LoginOut(BaseModel):
    """Resposta da etapa da senha: ainda NÃO é um acesso. `mfa_etapa` diz o que falta."""

    mfa_etapa: str  # "configurar" (primeiro acesso) ou "verificar"
    csrf_token: str


class MfaCodigoIn(_Entrada):
    codigo: str = Field(min_length=6, max_length=20)  # 6 dígitos do app, ou código de recuperação


class MfaCadastroOut(BaseModel):
    segredo: str
    uri: str
    qr: list[str]


class MfaConcluidaOut(BaseModel):
    csrf_token: str
    codigos_recuperacao: list[str] | None = None


class MfaCodigosOut(BaseModel):
    codigos_recuperacao: list[str]


class BaseIn(_Entrada):
    base: Literal["real", "sintetica"]


class TrocarSenhaIn(_Entrada):
    senha_atual: str = Field(min_length=1, max_length=128)
    nova_senha: str = Field(min_length=1, max_length=128)


class UsuarioCreate(_Entrada):
    username: str = Field(min_length=3, max_length=40)
    nome: str = Field(min_length=1, max_length=120)
    papel: str = Field(max_length=20)
    distrito_id: int | None = Field(default=None, ge=1)


class UsuarioUpdate(_Entrada):
    nome: str | None = Field(default=None, min_length=1, max_length=120)
    papel: str | None = Field(default=None, max_length=20)
    distrito_id: int | None = Field(default=None, ge=1)  # null explícito = tira a restrição
    ativo: bool | None = None


class UsuarioOut(BaseModel):
    id: int
    username: str
    nome: str
    papel: str
    distrito_id: int | None
    ativo: bool
    troca_senha_obrigatoria: bool
    mfa_ativo: bool
    bloqueado: bool
    ultimo_login_em: datetime | None
    criado_em: datetime


class MeOut(BaseModel):
    id: int
    username: str
    nome: str
    papel: str
    distrito_id: int | None
    troca_senha_obrigatoria: bool
    mfa_ativo: bool
    base_ativa: str = "real"
    bases_disponiveis: list[str] = ["real"]
    permissoes: list[str]
    csrf_token: str


class AuditoriaOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    em: datetime
    username: str | None
    acao: str
    entidade: str | None
    entidade_id: str | None
    detalhe: str | None
    ip: str | None
    sucesso: bool
