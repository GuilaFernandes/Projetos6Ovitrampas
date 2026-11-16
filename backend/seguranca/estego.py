"""Esteganografia: marca d'água INVISÍVEL nas imagens que o sistema exporta.

Para que serve (uso legítimo, não "esconder segredo"): rastrear vazamento. Todo relatório exportado
leva escondido, nos pixels, QUEM exportou, QUANDO e de qual base. Se a imagem aparecer onde não devia,
o administrador envia o arquivo em "Verificar marca d'água" e descobre a origem.

Como funciona (LSB com ordem secreta):
1. O dado (JSON) é **cifrado e autenticado** com Fernet, usando uma subchave só desta finalidade. Sem a chave
   ninguém lê nem forja uma marca (o mesmo vale pra editar: a autenticação falha).
2. Os bits são gravados no **bit menos significativo** de canais de cor (R, G, B). Mudar o LSB altera a cor em
   no máximo 1/255: invisível a olho nu.
3. A **ordem** dos pixels usados é uma permutação pseudoaleatória derivada da chave: quem não tem a chave não
   sabe onde estão os bits nem consegue apenas "varrer e ler".

Limites que precisam ficar claros (e estão na documentação):
* Só sobrevive a imagem **PNG sem perdas**. JPEG, redimensionar, recortar ou tirar print recomprime/reamostra
  os pixels e destrói a marca. Ela detecta cópia do arquivo exportado, não fotografia da tela.
* É rastreio, não proteção: quem sabe que existe pode regravar a imagem e remover a marca.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import secrets
import struct
from datetime import datetime, timezone

import numpy as np
from cryptography.fernet import Fernet, InvalidToken
from PIL import Image

from seguranca import cripto

MAGIA = b"OVT1"
CABECALHO_BYTES = len(MAGIA) + 2  # magia + tamanho (uint16)
MAX_PIXELS = 25_000_000  # barra "decompression bomb" ao abrir imagem enviada
Image.MAX_IMAGE_PIXELS = MAX_PIXELS


def _fernet() -> Fernet:
    return Fernet(base64.urlsafe_b64encode(cripto.subchave("estego")))


def _ordem(total_slots: int) -> np.ndarray:
    """Permutação secreta (depende da chave e do tamanho) dos slots de LSB."""
    semente = int.from_bytes(hmac.new(cripto.subchave("estego-ordem"), total_slots.to_bytes(8, "big"), hashlib.sha256).digest()[:8], "big")
    return np.random.default_rng(semente).permutation(total_slots)


def _bits(dados: bytes) -> np.ndarray:
    return np.unpackbits(np.frombuffer(dados, dtype=np.uint8))


def _bytes(bits: np.ndarray) -> bytes:
    return np.packbits(bits.astype(np.uint8)).tobytes()


def capacidade_bytes(img: Image.Image) -> int:
    return (img.width * img.height * 3) // 8 - CABECALHO_BYTES


def novo_nonce() -> str:
    return secrets.token_hex(8)


def criar_dados(usuario_id: int, username: str, base: str, nonce: str | None = None) -> dict:
    return {
        "v": 1,
        "u": usuario_id,
        "n": username,
        "t": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds") + "Z",
        "b": base,
        "id": nonce or novo_nonce(),
    }


def embutir(img: Image.Image, dados: dict) -> bytes:
    """Devolve o PNG (bytes) com `dados` escondidos. Levanta ValueError se a imagem for pequena demais."""
    token = _fernet().encrypt(json.dumps(dados, separators=(",", ":")).encode())
    carga = MAGIA + struct.pack(">H", len(token)) + token
    rgb = np.array(img.convert("RGB"), dtype=np.uint8)
    plano = rgb.reshape(-1)
    bits = _bits(carga)
    if len(bits) > plano.size:
        raise ValueError("Imagem pequena demais para esconder a marca d'água.")
    posicoes = _ordem(plano.size)[: len(bits)]
    plano[posicoes] = (plano[posicoes] & 0xFE) | bits
    saida = io.BytesIO()
    Image.fromarray(plano.reshape(rgb.shape), "RGB").save(saida, format="PNG")
    return saida.getvalue()


def ler_marca(png: bytes) -> dict | None:
    """Extrai e valida a marca. None = não há marca válida (imagem sem marca, alterada ou de outra chave)."""
    try:
        img = Image.open(io.BytesIO(png))
        if img.format != "PNG":
            return None
        img.load()
        plano = np.array(img.convert("RGB"), dtype=np.uint8).reshape(-1)
    except Exception:  # noqa: BLE001  (arquivo que não é imagem, corrompido, grande demais...)
        return None
    if plano.size < CABECALHO_BYTES * 8:
        return None
    ordem = _ordem(plano.size)
    cab = _bytes(plano[ordem[: CABECALHO_BYTES * 8]] & 1)
    if cab[: len(MAGIA)] != MAGIA:
        return None
    tamanho = struct.unpack(">H", cab[len(MAGIA):])[0]
    total_bits = (CABECALHO_BYTES + tamanho) * 8
    if tamanho == 0 or total_bits > plano.size:
        return None
    carga = _bytes(plano[ordem[:total_bits]] & 1)
    try:
        return json.loads(_fernet().decrypt(carga[CABECALHO_BYTES:]).decode())
    except (InvalidToken, ValueError):
        return None
