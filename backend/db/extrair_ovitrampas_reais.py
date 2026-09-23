"""Gera db/dados_ovitrampas/coletas.csv a partir das duas planilhas brutas de
campo (Distrito Sanitário I em 2020 e todos os Distritos em 2021, ciclo 26).

Os arquivos originais só existem na máquina de quem tem as planilhas do
cliente -- não são commitados. O CSV gerado por este script é o que fica
commitado em db/dados_ovitrampas/ e é o que o script de seed (não escrito
aqui) usa pra carregar o banco.

Roda com: python -m db.extrair_ovitrampas_reais [arquivo1.xls] [arquivo2.xlsx]

ATENÇÃO pra quem for ler o CSV gerado: o rótulo (ano, ciclo) NÃO é uma chave
confiável de janela de tempo -- os dois arquivos colidem em "ano=2021,
ciclo=26" com datas completamente diferentes (arquivo 1: 2021-01-02 a
2021-01-19; arquivo 2: 2021-12-12 a 2021-12-25). Quem for consumir este CSV
(ver db/seed_real.py) deve agrupar por (data_inicio, data_fim), não por
(ano, ciclo).
"""
import sys
from pathlib import Path

import pandas as pd

ARQUIVO1_DEFAULT = Path.home() / "Downloads" / "Planilha OVT DS-I 2020.xls"
ARQUIVO2_DEFAULT = Path.home() / "Downloads" / "ContagemOvos CICLO 26 - 2021 DS I ao VIII.xlsx"

DESTINO = Path(__file__).resolve().parent / "dados_ovitrampas"
SAIDA = DESTINO / "coletas.csv"

COLUNAS_SAIDA = [
    "ano",
    "ciclo",
    "data_inicio",
    "data_fim",
    "distrito",
    "bairro",
    "armadilha_codigo",
    "contagem_ovos",
]

# Arquivo 1 não tem coluna de distrito: a planilha inteira é do Distrito
# Sanitário I (nome do arquivo/título).
DISTRITO_ARQUIVO1 = 1

# Normalização de bairro do arquivo 1 pros nomes canônicos usados no arquivo 2
# (RECIFE ANTIGO, SANTO AMARO 01 e SANTO AMARO 02 são splits operacionais de
# campo da mesma área administrativa).
NORMALIZACAO_BAIRRO_ARQUIVO1 = {
    "RECIFE ANTIGO": "RECIFE",
    "SANTO AMARO 01": "SANTO AMARO",
    "SANTO AMARO 02": "SANTO AMARO",
}


def _extrair_arquivo1(caminho: Path) -> pd.DataFrame:
    """Lê a planilha do DS-I/2020. Cabeçalho real está na linha de índice 11."""
    df = pd.read_excel(caminho, sheet_name="RESULTADOS OVT", header=11)

    # Descarta linhas sem contagem de ovos -- são armadilhas fechadas,
    # extraviadas ou recusadas (ver coluna OBS: E/F/REC), não uma coleta com
    # contagem zero.
    df = df.dropna(subset=["NÚMEROOVOS"]).copy()

    df["BAIRRO"] = df["BAIRRO"].str.strip().str.upper()
    df["BAIRRO"] = df["BAIRRO"].replace(NORMALIZACAO_BAIRRO_ARQUIVO1)
    df["ANO_LINHA"] = df["DATA"].dt.year

    # data_inicio/data_fim de cada ciclo = min/max de DATA entre TODAS as
    # linhas daquele ciclo no arquivo (janela de tempo compartilhada por todos
    # os bairros do distrito, não por bairro individual).
    janela_ciclo = df.groupby("CICLO")["DATA"].agg(data_inicio="min", data_fim="max")

    # ano do ciclo = ano da menor data do ciclo. Dois ciclos (22 e 25) têm uma
    # única linha com data claramente errada (data de entrada trocada) que cai
    # no ano "errado" -- ver observações no relato final; seguimos a regra do
    # ano da data mínima e não corrigimos a data em si.
    ano_ciclo = janela_ciclo["data_inicio"].dt.year.rename("ano")

    janela_ciclo = janela_ciclo.join(ano_ciclo)

    saida = df.merge(janela_ciclo, on="CICLO", how="left")
    saida = saida.rename(columns={
        "CICLO": "ciclo",
        "ID. OVT": "armadilha_codigo",
        "NÚMEROOVOS": "contagem_ovos",
        "BAIRRO": "bairro",
    })
    saida["distrito"] = DISTRITO_ARQUIVO1
    saida["contagem_ovos"] = saida["contagem_ovos"].astype(int)
    saida["data_inicio"] = saida["data_inicio"].dt.strftime("%Y-%m-%d")
    saida["data_fim"] = saida["data_fim"].dt.strftime("%Y-%m-%d")

    return saida[COLUNAS_SAIDA].copy()


def _parse_data_ciclo(serie: pd.Series) -> pd.Series:
    """Datas de ciclo do arquivo 2 vêm como string dd/mm/yyyy, mas trata o
    caso de já vir como datetime (depende de como o pandas/openpyxl leu)."""
    if pd.api.types.is_datetime64_any_dtype(serie):
        return serie
    return pd.to_datetime(serie, format="%d/%m/%Y", dayfirst=True)


def _extrair_arquivo2(caminho: Path) -> pd.DataFrame:
    """Lê a planilha consolidada de 2021 (ciclo 26, todos os distritos)."""
    df = pd.read_excel(caminho, sheet_name=0, header=0)

    saida = df.rename(columns={
        "ID": "armadilha_codigo",
        "Ano": "ano",
        "Ciclo": "ciclo",
        "Quantidade manual": "contagem_ovos",
        "Distrito": "distrito",
        "Bairro": "bairro",
    }).copy()

    saida["bairro"] = saida["bairro"].str.strip().str.upper()
    saida["data_inicio"] = _parse_data_ciclo(df["Data início ciclo"]).dt.strftime("%Y-%m-%d")
    saida["data_fim"] = _parse_data_ciclo(df["Data fim ciclo"]).dt.strftime("%Y-%m-%d")
    saida["contagem_ovos"] = saida["contagem_ovos"].astype(int)
    saida["distrito"] = saida["distrito"].astype(int)

    return saida[COLUNAS_SAIDA].copy()


def main():
    caminho1 = Path(sys.argv[1]) if len(sys.argv) > 1 else ARQUIVO1_DEFAULT
    caminho2 = Path(sys.argv[2]) if len(sys.argv) > 2 else ARQUIVO2_DEFAULT

    for caminho in (caminho1, caminho2):
        if not caminho.exists():
            raise FileNotFoundError(
                f"Não encontrei {caminho}. As planilhas originais só existem na "
                "máquina de quem tem os dados do cliente -- não são commitadas. "
                f"O que deve ser commitado no lugar delas é o CSV gerado em {SAIDA}."
            )

    df1 = _extrair_arquivo1(caminho1)
    df2 = _extrair_arquivo2(caminho2)

    saida = pd.concat([df1, df2], ignore_index=True)
    saida = saida.sort_values(["ano", "ciclo", "distrito", "bairro", "armadilha_codigo"])

    DESTINO.mkdir(parents=True, exist_ok=True)
    saida.to_csv(SAIDA, index=False)

    armadilhas1 = set(df1["armadilha_codigo"])
    armadilhas2 = set(df2["armadilha_codigo"])
    intersecao = armadilhas1 & armadilhas2

    print(f"CSV gerado em {SAIDA}")
    print(f"Total de linhas: {len(saida)}")
    print(f"(ano, ciclo) distintos: {saida[['ano', 'ciclo']].drop_duplicates().shape[0]}")
    print(f"Bairros distintos: {saida['bairro'].nunique()}")
    print(f"Armadilhas distintas: {saida['armadilha_codigo'].nunique()}")
    print(f"Códigos de armadilha em ambos os arquivos: {len(intersecao)}")


if __name__ == "__main__":
    main()
