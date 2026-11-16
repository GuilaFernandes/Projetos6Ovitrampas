"""Gera uma BASE SINTÉTICA: cópia do banco real em que os ciclos que faltam dos bairros "curtos" são
preenchidos seguindo o padrão dos bairros que têm histórico completo.

    python scripts/gerar_base_sintetica.py                 # lê ovitrampas.db, grava ovitrampas_sintetico.db
    python scripts/gerar_base_sintetica.py --forcar        # recria se já existir
    python scripts/gerar_base_sintetica.py --semente 7     # outra rodada (a mesma semente dá sempre o mesmo resultado)

LEIA ANTES DE USAR OS NÚMEROS:
Dado sintético NÃO é informação nova sobre o mundo: ele só repete, em mais bairros, a estrutura que
os bairros completos já têm. Serve para testar telas, fluxos e o treino do modelo com mais volume.
Não serve para concluir nada sobre a realidade, e a nota do modelo medida nesta base mede o quanto ele
reaprende o gerador, não o quanto ele prevê a dengue. Por isso:
  * o banco real nunca é alterado (a cópia é feita com a API de backup do SQLite);
  * toda linha inventada é marcada em `coletas_sinteticas`, e `meta_base` guarda como foi gerada;
  * o app só entra nesta base por escolha explícita de um administrador, com faixa de aviso na tela;
  * usuários, sessões e auditoria NÃO são copiados (nenhuma credencial vai para a base de teste).

O padrão (tudo estimado nos bairros de referência, os que têm coleta em quase todos os ciclos):
  1. nível do bairro = média de ovos por armadilha;
  2. sazonalidade por mês do ano (encolhida em direção a zero, porque são poucos ciclos);
  3. um fator comum da cidade em cada ciclo (os bairros reais sobem e descem juntos): os bairros sintéticos
     herdam o fator REAL de cada ciclo;
  4. ruído próprio do bairro, com memória (AR(1)): quem vem alto tende a continuar alto no ciclo seguinte;
  5. dispersão entre armadilhas e a fração de armadilhas coletadas por ciclo.
O ciclo mais recente real de cada bairro curto é mantido exatamente como está; o passado é gerado "para trás"
a partir dele.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

TABELAS_QUE_NAO_VAO = ("usuarios", "sessoes", "auditoria", "codigos_recuperacao", "limite_taxa_eventos")
FRACAO_REFERENCIA = 0.8  # bairro de referência = coleta em pelo menos 80% dos ciclos de referência


def _caminho_do_banco_real() -> Path:
    url = os.getenv("OVITRAMPAS_DB_URL", "sqlite:///./ovitrampas.db")
    if not url.startswith("sqlite:///"):
        sys.exit("Este gerador cobre só SQLite.")
    caminho = Path(url.removeprefix("sqlite:///"))
    return caminho if caminho.is_absolute() else RAIZ / caminho


def copiar_banco(origem: Path, destino: Path) -> None:
    """Cópia consistente (API de backup), mesmo com o servidor no ar. Não escreve na origem."""
    src = sqlite3.connect(f"file:{origem.as_posix()}?mode=ro", uri=True)
    dst = sqlite3.connect(destino)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def _carregar(con: sqlite3.Connection):
    ciclos = con.execute("SELECT id, numero, data_inicio FROM ciclos ORDER BY numero").fetchall()
    armadilhas = con.execute("SELECT id, bairro_id FROM armadilhas").fetchall()
    coletas = con.execute(
        "SELECT a.bairro_id, c.ciclo_id, c.armadilha_id, c.contagem_ovos FROM coletas c JOIN armadilhas a ON a.id = c.armadilha_id"
    ).fetchall()
    return ciclos, armadilhas, coletas


def estimar_padrao(ciclos, armadilhas, coletas) -> dict:
    """Aprende o padrão nos bairros de referência. Tudo em média por armadilha COLETADA."""
    por_bairro_ciclo: dict[tuple[int, int], list[int]] = {}
    for bairro, ciclo, _, n in coletas:
        por_bairro_ciclo.setdefault((bairro, ciclo), []).append(n)
    n_arm = {}
    for _, bairro in armadilhas:
        n_arm[bairro] = n_arm.get(bairro, 0) + 1

    ids_ciclo = [c[0] for c in ciclos]
    bairros = sorted({b for b, _ in por_bairro_ciclo})
    cobertura_ciclos = {b: sum(1 for c in ids_ciclo if (b, c) in por_bairro_ciclo) for b in bairros}
    # os ciclos "de referência" são aqueles em que a maioria dos bairros de longo histórico foi monitorada
    longos = [b for b in bairros if cobertura_ciclos[b] >= FRACAO_REFERENCIA * len(ids_ciclo)]
    if len(longos) < 3:
        sys.exit("Há menos de 3 bairros com histórico quase completo: não há padrão confiável para copiar.")
    ciclos_ref = [c for c in ids_ciclo if sum((b, c) in por_bairro_ciclo for b in longos) >= FRACAO_REFERENCIA * len(longos)]

    media = {(b, c): float(np.mean(por_bairro_ciclo[(b, c)])) for b in longos for c in ciclos_ref if (b, c) in por_bairro_ciclo}
    nivel = {b: float(np.mean([media[(b, c)] for c in ciclos_ref if (b, c) in media])) for b in longos}
    logr = {(b, c): math.log((m + 1) / (nivel[b] + 1)) for (b, c), m in media.items()}
    mes = {c: datetime.fromisoformat(str(d)).month for c, _, d in ciclos}

    # 2) sazonalidade por mês (encolhida: com poucos ciclos por mês, a maior parte é ruído)
    por_mes: dict[int, list[float]] = {}
    for (b, c), v in logr.items():
        por_mes.setdefault(mes[c], []).append(v)
    saz = {m: float(np.mean(v)) * (len(v) / (len(v) + 6.0)) for m, v in por_mes.items()}

    # 3) fator comum da cidade em cada ciclo (média dos resíduos entre os bairros de referência)
    resid = {(b, c): v - saz.get(mes[c], 0.0) for (b, c), v in logr.items()}
    fator = {c: float(np.mean([resid[(b, c)] for b in longos if (b, c) in resid])) for c in ciclos_ref}
    # 4) ruído próprio, com memória
    idio = {(b, c): resid[(b, c)] - fator[c] for (b, c) in resid}
    sigma = float(np.std(list(idio.values())))
    pares = [(idio[(b, c0)], idio[(b, c1)]) for b in longos for c0, c1 in zip(ciclos_ref, ciclos_ref[1:]) if (b, c0) in idio and (b, c1) in idio]
    x0, x1 = np.array([p[0] for p in pares]), np.array([p[1] for p in pares])
    phi = float(np.clip((x0 * x1).sum() / max((x0 * x0).sum(), 1e-9), 0.0, 0.9))

    # 5) dispersão entre armadilhas do mesmo bairro/ciclo e fração coletada
    disp, cobertura = [], []
    for (b, c), vals in por_bairro_ciclo.items():
        if b in longos and c in ciclos_ref and len(vals) >= 5:
            m = np.mean(vals)
            if m > 0:
                disp.append(float(np.std(np.log1p(vals) - np.log1p(m))))
            cobertura.append(len(vals) / n_arm[b])
    return {
        "bairros_de_referencia": longos,
        "ciclos_de_referencia": ciclos_ref,
        "nivel_por_bairro_ref": nivel,
        "sazonalidade_por_mes": saz,
        "fator_comum_por_ciclo": fator,
        "sigma_proprio": sigma,
        "phi_ar1": phi,
        "dispersao_entre_armadilhas": float(np.mean(disp)) if disp else 0.5,
        "fracao_coletada": float(np.clip(np.mean(cobertura), 0.5, 1.0)),
        "mes_do_ciclo": mes,
    }


def gerar_linhas(ciclos, armadilhas, coletas, padrao: dict, semente: int) -> list[tuple[int, int, int]]:
    """[(armadilha_id, ciclo_id, contagem)] inventadas, só para bairros curtos e ciclos de referência."""
    rng = np.random.default_rng(semente)
    ref = set(padrao["bairros_de_referencia"])
    ciclos_ref = padrao["ciclos_de_referencia"]
    ultimo_ref = ciclos_ref[-1]
    pos = {c: i for i, c in enumerate(ciclos_ref)}
    saz, fator, mes = padrao["sazonalidade_por_mes"], padrao["fator_comum_por_ciclo"], padrao["mes_do_ciclo"]

    traps_do_bairro: dict[int, list[int]] = {}
    for a, b in armadilhas:
        traps_do_bairro.setdefault(b, []).append(a)
    reais: dict[tuple[int, int], dict[int, int]] = {}  # (bairro, ciclo) -> {armadilha: contagem}
    for b, c, a, n in coletas:
        reais.setdefault((b, c), {})[a] = n

    linhas = []
    for bairro in sorted({b for b, _ in reais} - ref):
        ciclos_reais = [c for c in ciclos_ref if (bairro, c) in reais]
        if not ciclos_reais:
            continue
        ancora = ciclos_reais[-1]  # o ciclo real mais recente do bairro: fica exatamente como está
        valores = reais[(bairro, ancora)]
        media_ancora = float(np.mean(list(valores.values())))
        nivel = (media_ancora + 1) / math.exp(saz.get(mes[ancora], 0.0) + fator[ancora]) - 1  # nivel tal que o resíduo próprio = 0 na âncora
        nivel = max(nivel, 0.0)
        # peso de cada armadilha (suavizado): armadilha que vive alta continua alta no passado
        peso = {a: (n + 1) / (media_ancora + 1) for a, n in valores.items()}
        for a in traps_do_bairro[bairro]:
            peso.setdefault(a, 1.0)

        eps, atual = {}, 0.0
        for c in reversed(ciclos_ref[: pos[ancora]]):  # do ciclo anterior à âncora até o primeiro, "para trás"
            atual = padrao["phi_ar1"] * atual + rng.normal(0, padrao["sigma_proprio"] * math.sqrt(1 - padrao["phi_ar1"] ** 2))
            eps[c] = atual
        for c, e in eps.items():
            if (bairro, c) in reais:
                continue  # o que é real nunca é sobrescrito
            media_c = (nivel + 1) * math.exp(saz.get(mes[c], 0.0) + fator[c] + e) - 1
            media_c = max(media_c, 0.0)
            traps = [a for a in traps_do_bairro[bairro] if rng.random() < padrao["fracao_coletada"]] or [traps_do_bairro[bairro][0]]
            for a in traps:
                s = padrao["dispersao_entre_armadilhas"]
                mu = (media_c + 1) * peso[a] * math.exp(rng.normal(0, s) - s * s / 2) - 1
                linhas.append((a, c, int(max(0, round(mu)))))
    return linhas


def gravar(con: sqlite3.Connection, linhas, padrao: dict, semente: int, origem: Path) -> None:
    con.execute("CREATE TABLE IF NOT EXISTS coletas_sinteticas (coleta_id INTEGER PRIMARY KEY)")
    con.execute("CREATE TABLE IF NOT EXISTS meta_base (chave TEXT PRIMARY KEY, valor TEXT NOT NULL)")
    for armadilha, ciclo, n in linhas:
        cur = con.execute("INSERT INTO coletas (armadilha_id, ciclo_id, contagem_ovos) VALUES (?, ?, ?)", (armadilha, ciclo, n))
        con.execute("INSERT INTO coletas_sinteticas (coleta_id) VALUES (?)", (cur.lastrowid,))
    resumo = {k: padrao[k] for k in ("sigma_proprio", "phi_ar1", "dispersao_entre_armadilhas", "fracao_coletada")}
    resumo["bairros_de_referencia"] = len(padrao["bairros_de_referencia"])
    resumo["ciclos_de_referencia"] = len(padrao["ciclos_de_referencia"])
    meta = {
        "sintetica": "1",
        "gerado_em": datetime.now().isoformat(timespec="seconds"),
        "semente": str(semente),
        "origem": origem.name,
        "linhas_inventadas": str(len(linhas)),
        "parametros": json.dumps(resumo, ensure_ascii=False),
        "aviso": "Dados gerados por regra a partir do padrão dos bairros completos. Não representam medições reais.",
    }
    con.executemany("INSERT OR REPLACE INTO meta_base (chave, valor) VALUES (?, ?)", list(meta.items()))
    con.commit()


def tirar_credenciais_e_calculos(con: sqlite3.Connection) -> None:
    """Nenhuma credencial vai pra base de teste; o risco e os alertas serão recalculados com o novo histórico."""
    for tabela in TABELAS_QUE_NAO_VAO:
        con.execute(f"DROP TABLE IF EXISTS {tabela}")  # nosec B608 (nomes de uma lista fixa)
    for tabela in ("risco_bairro", "alertas"):
        try:
            con.execute(f"DELETE FROM {tabela}")  # nosec B608 (nomes de uma lista fixa)
        except sqlite3.OperationalError:
            pass
    con.commit()


def recalcular_risco(destino: Path) -> dict:
    """Treina o modelo com a base preenchida e recalcula risco/alertas dentro dela."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    import coleta.models  # noqa: F401
    import previsao.models  # noqa: F401
    from previsao.service import recalcular_todos_os_bairros
    from shared.ajustes_schema import aplicar_ajustes_de_schema
    from shared.database import Base

    engine = create_engine(f"sqlite:///{destino.as_posix()}")
    tabelas = [t for n, t in Base.metadata.tables.items() if n in ("risco_bairro", "alertas", "distritos", "bairros", "armadilhas", "ciclos", "coletas")]
    Base.metadata.create_all(bind=engine, tables=tabelas)
    aplicar_ajustes_de_schema(engine)
    db = sessionmaker(bind=engine)()
    try:
        resultados = recalcular_todos_os_bairros(db)
        niveis: dict[str, int] = {}
        for r in resultados:
            niveis[str(getattr(r.nivel_risco, "value", r.nivel_risco))] = niveis.get(str(getattr(r.nivel_risco, "value", r.nivel_risco)), 0) + 1
        return niveis
    finally:
        db.close()
        engine.dispose()


def main() -> None:
    ap = argparse.ArgumentParser(description="Gera a base sintética (veja o topo do arquivo).")
    ap.add_argument("--origem", type=Path, default=None)
    ap.add_argument("--destino", type=Path, default=RAIZ / "ovitrampas_sintetico.db")
    ap.add_argument("--semente", type=int, default=2026)
    ap.add_argument("--forcar", action="store_true", help="recria o destino se já existir")
    args = ap.parse_args()

    origem = args.origem or _caminho_do_banco_real()
    if not origem.exists():
        sys.exit(f"Banco de origem não encontrado: {origem}")
    if args.destino.resolve() == origem.resolve():
        sys.exit("O destino não pode ser o próprio banco real.")
    if args.destino.exists():
        if not args.forcar:
            sys.exit(f"{args.destino} já existe. Use --forcar para recriar.")
        args.destino.unlink()

    copiar_banco(origem, args.destino)
    con = sqlite3.connect(args.destino)
    try:
        ciclos, armadilhas, coletas = _carregar(con)
        padrao = estimar_padrao(ciclos, armadilhas, coletas)
        linhas = gerar_linhas(ciclos, armadilhas, coletas, padrao, args.semente)
        gravar(con, linhas, padrao, args.semente, origem)
        tirar_credenciais_e_calculos(con)
    finally:
        con.close()
    niveis = recalcular_risco(args.destino)

    print(f"Base sintética criada: {args.destino}")
    print(f"  bairros de referência: {len(padrao['bairros_de_referencia'])} · ciclos de referência: {len(padrao['ciclos_de_referencia'])}")
    print(f"  padrão estimado: ruído próprio σ={padrao['sigma_proprio']:.2f} · memória φ={padrao['phi_ar1']:.2f} · "
          f"dispersão entre armadilhas {padrao['dispersao_entre_armadilhas']:.2f} · fração coletada {padrao['fracao_coletada']:.0%}")
    print(f"  coletas inventadas: {len(linhas)} (marcadas em coletas_sinteticas)")
    print(f"  risco recalculado na base sintética: {niveis}")
    print("O banco real não foi alterado.")


if __name__ == "__main__":
    main()
