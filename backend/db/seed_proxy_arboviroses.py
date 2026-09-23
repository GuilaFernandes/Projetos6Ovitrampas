"""Carrega o dado PROXY (casos de arbovirose, não ovitrampas de verdade) no
lugar do seed sintético.

ATENÇÃO: desde que a GEVACZ mandou as planilhas reais de contagem de ovos
(2026-09), este NÃO é mais o seed principal de dado real -- use `db.seed_real`
(backend/db/seed_real.py) pra isso. Este script fica só como alternativa/
fallback, caso algum dia falte histórico de ovitrampas de algum período e seja
útil comparar com o proxy de arbovirose.

Roda com: python -m db.seed_proxy_arboviroses

Os CSVs usados aqui vivem em `db/dados_proxy_arboviroses/` (dentro do
repositório), então qualquer pessoa que clonar o projeto consegue rodar isto
sem precisar da pasta `ovitrampas-ml` original -- eles foram extraídos dela uma
vez e commitados:

- `tabela_distrito.csv` -- nomes oficiais dos Distritos Sanitários (SINAN).
- `bairro_distrito.csv` -- bairro -> distrito (o distrito mais frequente nas
  notificações daquele bairro; extraído de arboviroses_consolidado_2019_2024.csv,
  que não foi commitado por ser grande -- ver extrair_dados_proxy_arboviroses.py).
- `risco_por_bairro_ciclo.csv` -- casos confirmados por bairro/ciclo de 15 dias,
  já agregados por ovitrampas-ml/scripts/agregar_risco_bairro.py.

A base é casos confirmados de dengue/chikungunya/zika (SINAN) agregados por
bairro em ciclos de 15 dias (24 por ano), NÃO contagem de ovos. Como proxy,
cada bairro ganha uma única "armadilha" sintética e `contagem_ovos` guarda o
número de casos confirmados do ciclo.
"""
import csv
from datetime import date, timedelta
from pathlib import Path

from coleta import models as coleta_models
from shared.database import Base, SessionLocal, engine

DADOS = Path(__file__).resolve().parent / "dados_proxy_arboviroses"
PRIMEIRO_ANO = 2019
CICLOS_POR_ANO = 24


def _distritos() -> dict[int, str]:
    with open(DADOS / "tabela_distrito.csv", encoding="utf-8", newline="") as f:
        rows = csv.reader(f, delimiter=";")
        next(rows)
        return {int(r[0]): r[1].strip() for r in rows}


def _bairro_para_distrito() -> dict[str, int]:
    with open(DADOS / "bairro_distrito.csv", encoding="utf-8", newline="") as f:
        return {r["nm_bairro"]: int(r["id_distrito"]) for r in csv.DictReader(f)}


def _casos() -> dict[tuple[str, int], int]:
    casos = {}
    with open(DADOS / "risco_por_bairro_ciclo.csv", encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            numero = (int(r["ano"]) - PRIMEIRO_ANO) * CICLOS_POR_ANO + int(r["ciclo"])
            casos[(r["nm_bairro"], numero)] = int(r["casos_confirmados"])
    return casos


def seed_proxy_arboviroses():
    nomes_distrito = _distritos()
    distrito_do_bairro = _bairro_para_distrito()
    casos = _casos()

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
    seed_proxy_arboviroses()
