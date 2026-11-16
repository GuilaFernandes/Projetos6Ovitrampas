"""Desenha o relatório de risco (PNG) que o usuário exporta. Só renderização; a marca d'água
esteganográfica é colocada por seguranca/estego.py na hora de entregar."""
from datetime import datetime

from PIL import Image, ImageDraw, ImageFont

COR_NIVEL = {"alto": (200, 62, 45), "medio": (214, 150, 28), "baixo": (46, 125, 82), "indisponivel": (150, 146, 130)}
ROTULO = {"alto": "Alto", "medio": "Médio", "baixo": "Baixo", "indisponivel": "Indisponível"}


_CANDIDATAS = ("DejaVuSans.ttf", "segoeui.ttf", "arial.ttf", "LiberationSans-Regular.ttf")


def _fonte(tamanho: int):
    """Fonte TrueType com acentos do português (a fonte embutida do Pillow não tem todos); se nenhuma
    existir no sistema, cai na embutida."""
    for nome in _CANDIDATAS:
        try:
            return ImageFont.truetype(nome, tamanho)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=tamanho)
    except TypeError:  # Pillow antigo: sem tamanho
        return ImageFont.load_default()


def desenhar(linhas: list[dict], base_ativa: str) -> Image.Image:
    """`linhas`: [{nome, nivel, prob_alto, contagem_atual}] já ordenadas. Barra = chance de risco alto."""
    altura_linha = 34
    largura = 1000
    altura = 150 + altura_linha * max(len(linhas), 1) + 40
    img = Image.new("RGB", (largura, altura), (252, 250, 243))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, largura, 84], fill=(31, 61, 54))
    d.text((28, 16), "Ovitrampas Recife · Risco por bairro", font=_fonte(28), fill=(255, 255, 255))
    d.text((28, 52), f"Gerado em {datetime.now():%d/%m/%Y %H:%M} · modelo de machine learning (Random Forest)", font=_fonte(15), fill=(217, 230, 211))
    if base_ativa == "sintetica":
        d.rectangle([0, 84, largura, 116], fill=(245, 185, 66))
        d.text((28, 91), "BASE SINTÉTICA: dados gerados para teste. Não use para decisões.", font=_fonte(16), fill=(74, 47, 0))
    y0 = 134
    d.text((28, y0 - 24), "Bairro", font=_fonte(13), fill=(120, 116, 100))
    d.text((300, y0 - 24), "Chance de risco alto", font=_fonte(13), fill=(120, 116, 100))
    for i, linha in enumerate(linhas):
        y = y0 + i * altura_linha
        d.text((28, y + 6), linha["nome"][:28], font=_fonte(16), fill=(40, 36, 26))
        d.rounded_rectangle([300, y + 6, 800, y + 24], radius=8, fill=(236, 232, 218))
        p = linha.get("prob_alto")
        if p:
            d.rounded_rectangle([300, y + 6, 300 + max(10, int(500 * p)), y + 24], radius=8, fill=COR_NIVEL.get(linha["nivel"], (150, 146, 130)))
        d.text((812, y + 6), "—" if p is None else f"{round(p * 100)}%", font=_fonte(16), fill=(40, 36, 26))
        d.text((870, y + 6), ROTULO.get(linha["nivel"], linha["nivel"]), font=_fonte(15), fill=COR_NIVEL.get(linha["nivel"], (90, 90, 90)))
    d.text((28, altura - 30), "Relatório de uso interno. Cada exportação é registrada e identificada.", font=_fonte(13), fill=(140, 136, 120))
    return img
