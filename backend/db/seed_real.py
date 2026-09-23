"""Carrega o dado REAL de ovitrampas (contagem de ovos de verdade, enviado pela
GEVACZ em 2026-09) no lugar do seed sintético.

Roda com: python -m db.seed_real

Lê `db/dados_ovitrampas/coletas.csv` (commitado no repositório, então qualquer
clone consegue rodar isto sem precisar das planilhas originais do cliente --
ver `db/extrair_ovitrampas_reais.py`, que é quem gera esse CSV a partir de:

- `Planilha OVT DS-I 2020.xls` -- só o Distrito Sanitário I, 26 ciclos
  (jan/2020 a jan/2021).
- `ContagemOvos CICLO 26 - 2021 DS I ao VIII.xlsx` -- os 8 distritos, mas só
  1 ciclo (dez/2021-jan/2022).

Cobertura ainda é parcial: histórico de vários ciclos só existe pro Distrito I;
os outros 7 distritos têm 1 ciclo só (por enquanto insuficiente pra calcular
risco -- ver MIN_CICLOS_HISTORICO em shared/config.py). Substituir por mais
remessas da GEVACZ é só rodar de novo `extrair_ovitrampas_reais.py` com os
arquivos novos e regerar o CSV.

Numeração de `Ciclo.numero` (sequencial global, exigido pelo schema): os dois
arquivos rotulam ciclos por (ano, número-dentro-do-ano), mas essa numeração
COLIDE entre as fontes -- o arquivo 1 tem um "ciclo 26" de 2021-01-02 a
2021-01-19 (ainda com data em jan/2021, só terminando o ciclo 26 iniciado em
2020), e o arquivo 2 rotula seu próprio ciclo como "ano 2021, ciclo 26"
também, mas de 2021-12-12 a 2021-12-25 -- uma janela completamente diferente.
Por isso a numeração global aqui é feita pela JANELA DE DATA REAL
(data_inicio, data_fim), não pelo rótulo (ano, ciclo) do CSV: agrupamos as
linhas por janela de data distinta, ordenamos cronologicamente, e numeramos
1, 2, 3... na ordem real -- isso separa corretamente as duas janelas que o
rótulo "2021/26" confundiria.
"""
import csv
from collections import defaultdict
from datetime import date
from pathlib import Path

from coleta import models as coleta_models
from shared.database import Base, SessionLocal, engine

CSV_COLETAS = Path(__file__).resolve().parent / "dados_ovitrampas" / "coletas.csv"


def _ler_linhas() -> list[dict]:
    with open(CSV_COLETAS, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def seed_real():
    linhas = _ler_linhas()

    # janelas de tempo distintas, ordenadas cronologicamente -- vira a numeração
    # global do Ciclo (ver docstring acima sobre a colisão de rótulo ano/ciclo).
    janelas = sorted({(r["data_inicio"], r["data_fim"]) for r in linhas})

    # bairro -> distrito e armadilha -> bairro (já validados como consistentes
    # em todo o CSV por extrair_ovitrampas_reais.py; um único valor por chave).
    distrito_do_bairro = {r["bairro"]: int(r["distrito"]) for r in linhas}
    bairro_da_armadilha = {r["armadilha_codigo"]: r["bairro"] for r in linhas}

    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        if db.query(coleta_models.Distrito).first():
            print("Já existe dado -- apague ovitrampas.db (com o servidor parado) e rode de novo.")
            return

        distritos = {}
        for cod in sorted(set(distrito_do_bairro.values())):
            d = coleta_models.Distrito(nome=f"Distrito Sanitário {cod}")
            db.add(d)
            db.flush()
            distritos[cod] = d

        bairros = {}
        for nome_bairro, cod_distrito in sorted(distrito_do_bairro.items()):
            b = coleta_models.Bairro(nome=nome_bairro, distrito_id=distritos[cod_distrito].id)
            db.add(b)
            db.flush()
            bairros[nome_bairro] = b

        armadilhas = {}
        for codigo, nome_bairro in sorted(bairro_da_armadilha.items()):
            a = coleta_models.Armadilha(codigo=codigo, bairro_id=bairros[nome_bairro].id)
            db.add(a)
            db.flush()
            armadilhas[codigo] = a

        ciclos = {}
        for numero, (inicio, fim) in enumerate(janelas, start=1):
            c = coleta_models.Ciclo(
                numero=numero,
                data_inicio=date.fromisoformat(inicio),
                data_fim=date.fromisoformat(fim),
            )
            db.add(c)
            db.flush()
            ciclos[(inicio, fim)] = c

        for r in linhas:
            ciclo = ciclos[(r["data_inicio"], r["data_fim"])]
            db.add(
                coleta_models.Coleta(
                    armadilha_id=armadilhas[r["armadilha_codigo"]].id,
                    ciclo_id=ciclo.id,
                    contagem_ovos=int(r["contagem_ovos"]),
                )
            )
        db.commit()
        print(
            f"Seed real ok: {len(distritos)} distritos, {len(bairros)} bairros, "
            f"{len(armadilhas)} armadilhas, {len(ciclos)} ciclos, {len(linhas)} coletas."
        )
    finally:
        db.close()


if __name__ == "__main__":
    seed_real()
