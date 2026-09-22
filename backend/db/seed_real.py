"""Carrega o dado real da pasta ovitrampas-ml no lugar do seed sintético.

Roda com: python -m db.seed_real [caminho/para/ovitrampas-ml]

ATENÇÃO: a base disponível NÃO é de ovitrampas. São casos confirmados de
dengue/chikungunya/zika (SINAN) agregados por bairro em ciclos de 15 dias (24 por
ano, ver ovitrampas-ml/scripts/agregar_risco_bairro.py). Como proxy, cada bairro
ganha uma única "armadilha" sintética e `contagem_ovos` guarda o número de casos
confirmados do ciclo. Quando a base real de ovitrampas da GEVACZ chegar, basta
popular as mesmas tabelas com ela.
"""
import csv
import os
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

from coleta import models as coleta_models
from shared.database import Base, SessionLocal, engine

DEFAULT_ROOT = Path.home() / "Desktop" / "ovitrampas-ml"
PRIMEIRO_ANO = 2019
CICLOS_POR_ANO = 24


def _distritos(raw: Path) -> dict[int, str]:
    with open(raw / "tabela_distrito.csv", encoding="utf-8", newline="") as f:
        rows = csv.reader(f, delimiter=";")
        next(rows)
        return {int(r[0]): r[1].strip() for r in rows}


def _bairro_para_distrito(processed: Path) -> dict[str, int]:
    votos: dict[str, Counter] = defaultdict(Counter)
    with open(processed / "arboviroses_consolidado_2019_2024.csv", encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            if r["nm_bairro"] and r["id_distrito"]:
                votos[r["nm_bairro"].strip().upper()][int(float(r["id_distrito"]))] += 1
    return {b: c.most_common(1)[0][0] for b, c in votos.items()}


def _casos(processed: Path) -> dict[tuple[str, int], int]:
    casos = {}
    with open(processed / "risco_por_bairro_ciclo.csv", encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            numero = (int(r["ano"]) - PRIMEIRO_ANO) * CICLOS_POR_ANO + int(r["ciclo"])
            casos[(r["nm_bairro"], numero)] = int(r["casos_confirmados"])
    return casos


def seed_real(root: Path):
    data = root / "data"
    nomes_distrito = _distritos(data / "raw")
    distrito_do_bairro = _bairro_para_distrito(data / "processed")
    casos = _casos(data / "processed")

    bairros = sorted({b for b, _ in casos})
    ultimo = max(n for _, n in casos)

    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        if db.query(coleta_models.Distrito).first():
            print("Já existe dado -- apague ovitrampas.db (com o servidor parado) e rode de novo.")
            return

        distritos = {}
        for nome_bairro in bairros:
            cod = distrito_do_bairro.get(nome_bairro)
            if cod is None:
                print(f"Aviso: bairro sem distrito, ignorado: {nome_bairro}")
                continue
            if cod not in distritos:
                d = coleta_models.Distrito(nome=nomes_distrito.get(cod, f"Distrito {cod}"))
                db.add(d)
                db.flush()
                distritos[cod] = d

        armadilhas = {}
        for nome_bairro in bairros:
            cod = distrito_do_bairro.get(nome_bairro)
            if cod is None:
                continue
            b = coleta_models.Bairro(nome=nome_bairro, distrito_id=distritos[cod].id)
            db.add(b)
            db.flush()
            a = coleta_models.Armadilha(codigo=f"CASOS-{nome_bairro}", bairro_id=b.id)
            db.add(a)
            db.flush()
            armadilhas[nome_bairro] = a

        ciclos = {}
        for numero in range(1, ultimo + 1):
            ano, ciclo = divmod(numero - 1, CICLOS_POR_ANO)
            inicio = date(PRIMEIRO_ANO + ano, 1, 1) + timedelta(days=15 * ciclo)
            c = coleta_models.Ciclo(numero=numero, data_inicio=inicio, data_fim=inicio + timedelta(days=14))
            db.add(c)
            db.flush()
            ciclos[numero] = c

        # ausência de linha no CSV = nenhum caso confirmado naquele ciclo (contagem 0)
        for nome_bairro, a in armadilhas.items():
            for numero, c in ciclos.items():
                db.add(
                    coleta_models.Coleta(
                        armadilha_id=a.id,
                        ciclo_id=c.id,
                        contagem_ovos=casos.get((nome_bairro, numero), 0),
                    )
                )
        db.commit()
        print(f"Seed real ok: {len(distritos)} distritos, {len(armadilhas)} bairros, {len(ciclos)} ciclos.")
    finally:
        db.close()


if __name__ == "__main__":
    seed_real(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(os.environ.get("OVITRAMPAS_ML", DEFAULT_ROOT)))
