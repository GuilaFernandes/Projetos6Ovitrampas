"""Gera os CSVs de db/dados_proxy_arboviroses/ a partir da pasta ovitrampas-ml
original (dado PROXY -- ver aviso em seed_proxy_arboviroses.py; não é mais o
seed principal desde que chegaram as planilhas reais de ovitrampas).

Só precisa rodar de novo se a base em ovitrampas-ml mudar. O resultado (uns
poucos KB) fica commitado no repositório em db/dados_proxy_arboviroses/, então
quem clona o projeto não precisa deste script nem da pasta ovitrampas-ml -- só
do seed_proxy_arboviroses.py.

Roda com: python -m db.extrair_dados_proxy_arboviroses [caminho/para/ovitrampas-ml]
"""
import csv
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path

DESTINO = Path(__file__).resolve().parent / "dados_proxy_arboviroses"


def extrair(root: Path):
    dados = root / "data"
    DESTINO.mkdir(parents=True, exist_ok=True)

    shutil.copy(dados / "raw" / "tabela_distrito.csv", DESTINO / "tabela_distrito.csv")
    shutil.copy(dados / "processed" / "risco_por_bairro_ciclo.csv", DESTINO / "risco_por_bairro_ciclo.csv")

    # bairro -> distrito mais frequente nas notificações daquele bairro (o
    # consolidado tem ~10MB, então extraímos só o mapeamento, sem commitar o
    # arquivo inteiro).
    votos: dict[str, Counter] = defaultdict(Counter)
    with open(dados / "processed" / "arboviroses_consolidado_2019_2024.csv", encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            if r["nm_bairro"] and r["id_distrito"]:
                votos[r["nm_bairro"].strip().upper()][int(float(r["id_distrito"]))] += 1

    with open(DESTINO / "bairro_distrito.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["nm_bairro", "id_distrito"])
        for bairro, c in sorted(votos.items()):
            w.writerow([bairro, c.most_common(1)[0][0]])

    print(f"Extraído para {DESTINO}: {len(votos)} bairros mapeados.")


if __name__ == "__main__":
    extrair(Path(sys.argv[1]) if len(sys.argv) > 1 else Path.home() / "Desktop" / "ovitrampas-ml")
