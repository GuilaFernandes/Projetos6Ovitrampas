"""Criptografia do sistema: UMA chave-mestra, subchaves por finalidade e campos cifrados no banco.

* **Chave-mestra** (`OVITRAMPAS_MFA_KEY`, ou o arquivo `segredos/mfa.key`): 32 bytes aleatórios em base64.
  Pode ter várias separadas por vírgula (ou uma por linha no arquivo): a **primeira** cifra, todas
  decifram. É assim que se faz **rotação de chave** sem perder nada (ver `rotacionar_chaves.py`).
* **Subchaves por finalidade** (HKDF-SHA256): a mesma mestra gera uma chave diferente para cada uso
  ("campos", "auditoria", "estego"). Vazar a chave de um uso não entrega a dos outros (separação de domínio).
* **Campos cifrados** (`TextoCifrado`): dado pessoal (nome, IP, navegador) vai cifrado para o banco com
  Fernet (AES-128-CBC + HMAC-SHA256: confidencialidade + integridade). Valor antigo, gravado em claro
  antes desta mudança, continua legível e passa a ser cifrado na próxima gravação.
"""
from __future__ import annotations

import base64
import os
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy.types import Text, TypeDecorator

from seguranca import config

PREFIXO = "enc1:"  # marca de campo cifrado (versão 1 do formato)


# --------------------------------------------------------------------------------------
# Chave-mestra
# --------------------------------------------------------------------------------------
def _ler_mestras_brutas() -> list[str]:
    if config.MFA_CHAVE_ENV:
        return [k.strip() for k in config.MFA_CHAVE_ENV.split(",") if k.strip()]
    caminho = config.MFA_ARQUIVO_CHAVE
    if not os.path.exists(caminho):
        os.makedirs(os.path.dirname(caminho), exist_ok=True)
        # "x": nunca sobrescreve uma chave existente (perdê-la = dado cifrado irrecuperável)
        with open(caminho, "xb") as f:
            f.write(Fernet.generate_key())
        try:
            os.chmod(caminho, 0o600)
        except OSError:
            pass
    with open(caminho, "rb") as f:
        return [linha.strip().decode() for linha in f.read().splitlines() if linha.strip()]


@lru_cache(maxsize=1)
def mestras() -> tuple[bytes, ...]:
    """As chaves-mestras (a primeira é a atual), em bytes crus."""
    chaves = tuple(base64.urlsafe_b64decode(k) for k in _ler_mestras_brutas())
    if not chaves or any(len(k) != 32 for k in chaves):
        raise ValueError("Chave-mestra inválida: precisa ter 32 bytes em base64 (use `python -m seguranca.mfa --gerar-chave`).")
    return chaves


def esquecer_cache() -> None:
    """Relê as chaves (depois de uma rotação, e nos testes)."""
    mestras.cache_clear()
    fernet_mestre.cache_clear()
    _fernet_campos.cache_clear()


# --------------------------------------------------------------------------------------
# Subchaves (HKDF) e Fernet
# --------------------------------------------------------------------------------------
def subchave(proposito: str, mestra: bytes | None = None) -> bytes:
    """32 bytes derivados da mestra para UMA finalidade."""
    return HKDF(
        algorithm=hashes.SHA256(), length=32, salt=None, info=f"ovitrampas:{proposito}".encode()
    ).derive(mestra if mestra is not None else mestras()[0])


def subchaves(proposito: str) -> list[bytes]:
    """A subchave de cada mestra (atual primeiro): quem verifica tenta todas, pra aceitar o que veio antes da rotação."""
    return [subchave(proposito, m) for m in mestras()]


def _fernet_de(chave32: bytes) -> Fernet:
    return Fernet(base64.urlsafe_b64encode(chave32))


@lru_cache(maxsize=1)
def fernet_mestre() -> MultiFernet:
    """Fernet com a mestra CRUA (formato dos segredos de MFA já gravados). Cifra com a 1ª, decifra com todas."""
    return MultiFernet([_fernet_de(m) for m in mestras()])


@lru_cache(maxsize=1)
def _fernet_campos() -> MultiFernet:
    return MultiFernet([_fernet_de(k) for k in subchaves("campos")])


def cifrar_campo(texto: str) -> str:
    return PREFIXO + _fernet_campos().encrypt(texto.encode()).decode()


def decifrar_campo(valor: str) -> str:
    """Devolve o texto claro. Valor sem o prefixo é dado antigo em claro: devolve como está."""
    if not valor.startswith(PREFIXO):
        return valor
    try:
        return _fernet_campos().decrypt(valor[len(PREFIXO):].encode()).decode()
    except (InvalidToken, ValueError):
        return "[ilegível: chave errada]"


def precisa_recifrar(valor: str) -> bool:
    """True se o valor está em claro ou cifrado com uma chave que não é a atual (para a rotação)."""
    if not valor.startswith(PREFIXO):
        return True
    try:
        _fernet_de(subchave("campos")).decrypt(valor[len(PREFIXO):].encode())
        return False
    except (InvalidToken, ValueError):
        return True


class TextoCifrado(TypeDecorator):
    """Coluna de texto que o banco guarda CIFRADA e o código enxerga em claro, sem mudar nenhuma consulta."""

    impl = Text
    cache_ok = True

    def process_bind_param(self, valor, dialeto):
        if valor is None or valor == "":
            return valor
        return cifrar_campo(valor)

    def process_result_value(self, valor, dialeto):
        if valor is None or valor == "":
            return valor
        return decifrar_campo(valor)
