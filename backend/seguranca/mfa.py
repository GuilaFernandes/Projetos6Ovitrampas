"""Verificação em duas etapas (TOTP, RFC 6238) e códigos de recuperação.

Tudo aqui é função pura/utilitário, sem HTTP. O fluxo (quem chama o quê) está em service.py.

    python -m seguranca.mfa --gerar-chave     # gera uma chave nova pra OVITRAMPAS_MFA_KEY
"""
import base64
import hashlib
import hmac
import os
import secrets
import struct
import time
from functools import lru_cache
from urllib.parse import quote

from cryptography.fernet import Fernet, InvalidToken

from seguranca import config

PASSO_S = 30
DIGITOS = 6
JANELA = 1  # aceita o passo anterior e o seguinte (relógio do celular um pouco fora)
_ALFABETO_RECUPERACAO = "abcdefghjkmnpqrstuvwxyz23456789"  # sem 0/o/1/l/i


# --------------------------------------------------------------------------------------
# TOTP
# --------------------------------------------------------------------------------------
def gerar_segredo() -> str:
    """160 bits aleatórios em base32 (o formato que os apps autenticadores esperam)."""
    return base64.b32encode(secrets.token_bytes(20)).decode()


def passo_atual(agora: float | None = None) -> int:
    return int((time.time() if agora is None else agora) // PASSO_S)


def codigo_totp(segredo: str, passo: int) -> str:
    chave = base64.b32decode(segredo, casefold=True)
    h = hmac.new(chave, struct.pack(">Q", passo), hashlib.sha1).digest()
    desloc = h[-1] & 0x0F
    numero = (struct.unpack(">I", h[desloc:desloc + 4])[0] & 0x7FFFFFFF) % (10 ** DIGITOS)
    return f"{numero:0{DIGITOS}d}"


def verificar_totp(segredo: str, codigo: str, ultimo_passo: int = 0, agora: float | None = None) -> int | None:
    """Devolve o passo em que o código vale, ou None. Só aceita passo MAIOR que `ultimo_passo`:
    o mesmo código não entra duas vezes (quem espiou por cima do ombro não reaproveita)."""
    codigo = "".join(ch for ch in (codigo or "") if ch.isdigit())
    if len(codigo) != DIGITOS:
        return None
    atual = passo_atual(agora)
    achado = None
    for passo in range(atual - JANELA, atual + JANELA + 1):  # sem "return" antecipado: tempo constante
        if passo > ultimo_passo and hmac.compare_digest(codigo_totp(segredo, passo), codigo):
            achado = passo
    return achado


def uri_otpauth(segredo: str, conta: str) -> str:
    emissor = quote(config.MFA_EMISSOR)
    return (
        f"otpauth://totp/{emissor}:{quote(conta)}?secret={segredo}&issuer={emissor}"
        f"&algorithm=SHA1&digits={DIGITOS}&period={PASSO_S}"
    )


def matriz_qr(texto: str) -> list[str]:
    """QR como linhas de '0'/'1' (o navegador desenha em SVG -- sem imagem, sem script externo)."""
    import segno

    return ["".join("1" if celula else "0" for celula in linha) for linha in segno.make(texto, error="m", micro=False).matrix]


# --------------------------------------------------------------------------------------
# Segredo cifrado no banco (um vazamento do .db sozinho não entrega os segredos TOTP)
# --------------------------------------------------------------------------------------
@lru_cache(maxsize=1)
def _fernet() -> Fernet:
    if config.MFA_CHAVE_ENV:
        return Fernet(config.MFA_CHAVE_ENV.encode())
    caminho = config.MFA_ARQUIVO_CHAVE
    if not os.path.exists(caminho):
        os.makedirs(os.path.dirname(caminho), exist_ok=True)
        # "x": nunca sobrescreve uma chave existente (perdê-la = ninguém mais passa na 2ª etapa)
        with open(caminho, "xb") as f:
            f.write(Fernet.generate_key())
        try:
            os.chmod(caminho, 0o600)
        except OSError:
            pass
    with open(caminho, "rb") as f:
        return Fernet(f.read().strip())


def cifrar(segredo: str) -> str:
    return _fernet().encrypt(segredo.encode()).decode()


def decifrar(cifrado: str) -> str | None:
    try:
        return _fernet().decrypt(cifrado.encode()).decode()
    except (InvalidToken, ValueError):
        return None


# --------------------------------------------------------------------------------------
# Códigos de recuperação
# --------------------------------------------------------------------------------------
def gerar_codigos_recuperacao(quantidade: int | None = None) -> list[str]:
    quantidade = quantidade or config.MFA_QTD_CODIGOS_RECUPERACAO
    codigos = []
    for _ in range(quantidade):
        bruto = "".join(secrets.choice(_ALFABETO_RECUPERACAO) for _ in range(10))
        codigos.append(f"{bruto[:5]}-{bruto[5:]}")
    return codigos


def normalizar_codigo_recuperacao(codigo: str) -> str:
    return "".join(ch for ch in (codigo or "").lower() if ch.isalnum())


def hash_codigo_recuperacao(codigo: str) -> str:
    return hashlib.sha256(normalizar_codigo_recuperacao(codigo).encode()).hexdigest()


def parece_codigo_recuperacao(codigo: str) -> bool:
    n = normalizar_codigo_recuperacao(codigo)
    return len(n) == 10  # o código do app tem 6 dígitos; o de recuperação, 10 caracteres


if __name__ == "__main__":
    import sys

    if "--gerar-chave" in sys.argv:
        print(Fernet.generate_key().decode())
    else:
        print(__doc__)
