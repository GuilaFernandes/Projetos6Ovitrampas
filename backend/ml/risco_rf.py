"""Modelo de risco: Random Forest treinado com a base de ovos do próprio sistema.

Substitui a regra estatística antiga na decisão do nível de risco. O que ele faz:

    "Olhando o histórico de ovos de um bairro até agora, o próximo ciclo vai ficar
     abaixo, perto ou bem acima do normal dele?"

* **Alvo** (o que ele aprende a prever): a classe do ciclo seguinte, definida como sempre foi
  neste projeto -- contagem ÷ média dos (até 6) ciclos anteriores: acima de 1,5 = alto,
  acima de 1,0 = médio, senão baixo (limiares em shared/config.py).
* **Entradas**: só o passado -- totais dos 3 últimos ciclos, tendência, o quanto está acima
  da média, a média dos 6 últimos e o mês. Nada do ciclo que ele tenta prever (sem "vazamento").
* **Treino**: todos os pares (bairro, ciclo) com pelo menos 3 ciclos de histórico, juntos.
* **Avaliação honesta**: validação temporal "walk-forward" -- pra cada um dos últimos ciclos,
  treina só com os ciclos anteriores e prevê aquele. Nunca embaralha o tempo.

Treina em memória, rápido e determinístico (`random_state=42`), a partir do banco: não existe
arquivo de modelo (pickle) pra adulterar, e retreina sozinho quando entram dados novos.

Limite que precisa ficar claro: só os bairros com histórico longo servem de exemplo. Com poucos
bairros e poucos ciclos o modelo aprende pouco -- a avaliação abaixo mede isso e a tela mostra.
"""
from __future__ import annotations

import hashlib
import threading
from dataclasses import dataclass
from statistics import mean

import numpy as np
import sklearn
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import accuracy_score, f1_score, precision_score, recall_score, roc_auc_score

from shared.config import (
    JANELA_HISTORICO_CICLOS,
    LIMIAR_RISCO_ALTO,
    LIMIAR_RISCO_MEDIO,
    MIN_CICLOS_HISTORICO,
)

NOMES = ["baixo", "medio", "alto"]  # classe 0, 1, 2
FEATURES = ["lag1", "lag2", "media_movel_3", "tendencia", "lag1_rel", "mm3_rel", "media_6", "mes"]
MIN_LINHAS_TREINO = 60  # abaixo disso não dá pra aprender nada confiável: risco fica "indisponível"
ULTIMOS_CICLOS_AVALIACAO = 12

# Pouca árvore profunda decora o ruído de uma base pequena; árvores rasas e folhas grandes
# generalizam melhor. Valores escolhidos olhando a própria validação temporal desta base
# (por isso a nota medida é um pouco otimista -- ver docs).
HIPERPARAMETROS = dict(
    n_estimators=300, min_samples_leaf=15, max_depth=3, class_weight="balanced", random_state=42, n_jobs=1
)


# --------------------------------------------------------------------------------------
# Montagem dos exemplos
# --------------------------------------------------------------------------------------
def rotular(total: float, anteriores: list[float]) -> int:
    """Classe (0 baixo, 1 médio, 2 alto) de um ciclo em relação à média dos anteriores."""
    media = mean(anteriores)
    if media == 0:
        return 2 if total > 0 else 0
    razao = total / media
    return 2 if razao > LIMIAR_RISCO_ALTO else 1 if razao > LIMIAR_RISCO_MEDIO else 0


def montar_entradas(totais_ate_agora: list[float], mes: int) -> list[float]:
    """Entradas pra prever o ciclo SEGUINTE a `totais_ate_agora` (precisa de 3+ ciclos)."""
    l1, l2, l3 = totais_ate_agora[-1], totais_ate_agora[-2], totais_ate_agora[-3]
    m6 = mean(totais_ate_agora[-JANELA_HISTORICO_CICLOS:])
    mm3 = (l1 + l2 + l3) / 3

    def rel(v: float) -> float:
        return v / m6 if m6 > 0 else 0.0

    return [l1, l2, mm3, l1 - l2, rel(l1), rel(mm3), m6, float(mes)]


def montar_exemplos(series: dict[int, list]):
    """(X, y, numeros_dos_ciclos, bairros) com uma linha por (bairro, ciclo com histórico)."""
    X, y, numeros, bairros = [], [], [], []
    for bairro_id, serie in series.items():
        totais = [t for _, _, t in serie]
        for i in range(MIN_CICLOS_HISTORICO, len(serie)):
            numero, inicio, total = serie[i]
            X.append(montar_entradas(totais[:i], inicio.month))
            y.append(rotular(total, totais[max(0, i - JANELA_HISTORICO_CICLOS):i]))
            numeros.append(numero)
            bairros.append(bairro_id)
    return np.array(X, dtype=float), np.array(y, dtype=int), np.array(numeros), np.array(bairros)


def _assinatura(series: dict[int, list]) -> str:
    h = hashlib.sha256()
    for bairro_id in sorted(series):
        h.update(repr((bairro_id, [(n, i.isoformat(), t) for n, i, t in series[bairro_id]])).encode())
    return h.hexdigest()


def _novo_rf(n_estimators: int | None = None) -> RandomForestClassifier:
    params = dict(HIPERPARAMETROS)
    if n_estimators:
        params["n_estimators"] = n_estimators
    return RandomForestClassifier(**params)


# --------------------------------------------------------------------------------------
# Modelo de uso
# --------------------------------------------------------------------------------------
@dataclass
class ModeloRisco:
    rf: RandomForestClassifier
    n_exemplos: int
    distribuicao: dict[str, int]
    bairros_com_historico: int

    def prever(self, totais_ate_agora: list[float], mes_do_proximo_ciclo: int) -> tuple[str, float]:
        """(nível previsto pro próximo ciclo, chance de risco alto 0–1)."""
        entradas = np.array([montar_entradas(totais_ate_agora, mes_do_proximo_ciclo)])
        proba = self.rf.predict_proba(entradas)[0]
        classes = [int(c) for c in self.rf.classes_]
        escolhida = classes[int(np.argmax(proba))]
        prob_alto = float(proba[classes.index(2)]) if 2 in classes else 0.0
        return NOMES[escolhida], prob_alto


_trava = threading.Lock()
_cache: dict[str, object] = {}  # {"modelo:<assinatura>": ModeloRisco|None, "avaliacao:<assinatura>": dict}
_MAX_NO_CACHE = 8  # duas bases (real e sintética) alternando não podem ficar retreinando a cada troca


def treinar(series: dict[int, list]) -> ModeloRisco | None:
    X, y, _, bairros = montar_exemplos(series)
    if len(y) < MIN_LINHAS_TREINO or len(set(y.tolist())) < 2:
        return None
    rf = _novo_rf().fit(X, y)
    return ModeloRisco(
        rf=rf,
        n_exemplos=int(len(y)),
        distribuicao={NOMES[c]: int((y == c).sum()) for c in (0, 1, 2)},
        bairros_com_historico=int(len(set(bairros.tolist()))),
    )


def obter_modelo(series: dict[int, list]) -> ModeloRisco | None:
    """Modelo treinado com ESTES dados (reaproveita se nada mudou; retreina se mudou)."""
    chave = "modelo:" + _assinatura(series)
    with _trava:
        if chave not in _cache:
            _guardar(chave, treinar(series))
        return _cache[chave]


def _guardar(chave: str, valor) -> None:
    while len(_cache) >= _MAX_NO_CACHE:
        _cache.pop(next(iter(_cache)))  # descarta o mais antigo
    _cache[chave] = valor


def reiniciar() -> None:
    with _trava:
        _cache.clear()


# --------------------------------------------------------------------------------------
# Avaliação (validação temporal walk-forward)
# --------------------------------------------------------------------------------------
def _metricas(y_real: np.ndarray, y_pred: np.ndarray, p_alto: np.ndarray) -> dict:
    alto_real, alto_pred = y_real == 2, y_pred == 2
    pode_auc = alto_real.any() and (~alto_real).any()
    return {
        "previsoes": int(len(y_real)),
        "ciclos_de_alto_real": int(alto_real.sum()),
        "acerto_geral": float(accuracy_score(y_real, y_pred)),
        "f1_macro": float(f1_score(y_real, y_pred, average="macro", labels=[0, 1, 2], zero_division=0)),
        "recall_alto": float(recall_score(alto_real, alto_pred, zero_division=0)),
        "precisao_alto": float(precision_score(alto_real, alto_pred, zero_division=0)),
        "auc_alto": float(roc_auc_score(alto_real, p_alto)) if pode_auc else None,
    }


def avaliar(series: dict[int, list]) -> dict:
    """Pra cada um dos últimos ciclos: treina só com os anteriores e prevê aquele ciclo."""
    chave = "avaliacao:" + _assinatura(series)
    with _trava:
        if chave not in _cache:
            _guardar(chave, _avaliar_sem_cache(series))
        return _cache[chave]


def _avaliar_sem_cache(series: dict[int, list]) -> dict:
    X, y, numeros, _ = montar_exemplos(series)
    if len(y) < MIN_LINHAS_TREINO:
        return {"disponivel": False, "motivo": f"Poucos exemplos ({len(y)}); são necessários pelo menos {MIN_LINHAS_TREINO}."}
    reais, previstos, probs = [], [], []
    for corte in sorted(set(numeros.tolist()))[-ULTIMOS_CICLOS_AVALIACAO:]:
        tr, te = numeros < corte, numeros == corte
        if tr.sum() < MIN_LINHAS_TREINO or len(set(y[tr].tolist())) < 2:
            continue
        rf = _novo_rf().fit(X[tr], y[tr])
        classes = [int(c) for c in rf.classes_]
        proba = rf.predict_proba(X[te])
        reais += y[te].tolist()
        previstos += [classes[int(k)] for k in np.argmax(proba, axis=1)]
        probs += (proba[:, classes.index(2)] if 2 in classes else np.zeros(te.sum())).tolist()
    if not reais:
        return {"disponivel": False, "motivo": "Ainda não há ciclos suficientes para validar com o tempo."}
    return {"disponivel": True, **_metricas(np.array(reais), np.array(previstos), np.array(probs))}


# --------------------------------------------------------------------------------------
# Descrição pra tela
# --------------------------------------------------------------------------------------
def descrever(series: dict[int, list], sintetica: bool = False) -> dict:
    modelo = obter_modelo(series)
    avaliacao = avaliar(series)
    ciclos = sorted({n for s in series.values() for n, _, _ in s})
    avisos = []
    if sintetica:
        avisos.append(
            "BASE SINTÉTICA: parte destes dados foi inventada por um gerador que copia o padrão dos bairros completos. "
            "A nota abaixo mede o quanto o modelo reaprende esse gerador, e NÃO o quanto ele prevê a realidade."
        )
    if modelo is None:
        avisos.append(
            f"Dados insuficientes para treinar (mínimo de {MIN_LINHAS_TREINO} exemplos com pelo menos "
            f"{MIN_CICLOS_HISTORICO} ciclos de histórico). Enquanto isso, o risco fica 'indisponível'."
        )
    else:
        if modelo.bairros_com_historico < 10:
            avisos.append(
                f"Só {modelo.bairros_com_historico} bairros têm histórico longo o bastante para servir de exemplo; "
                "os demais ficam 'indisponível' até acumularem ciclos. Cada análise nova importada melhora o modelo."
            )
        if modelo.distribuicao.get("alto", 0) < 30:
            avisos.append(
                f"Há só {modelo.distribuicao.get('alto', 0)} exemplos de risco alto no histórico: "
                "a previsão de risco alto é pouco confiável."
            )
        if avaliacao.get("disponivel") and (avaliacao["auc_alto"] or 0) < 0.7:
            avisos.append("Na validação com o tempo o modelo teve desempenho limitado: use o nível previsto como apoio, junto das contagens reais.")
    return {
        "algoritmo": "Random Forest (300 árvores rasas)",
        "variaveis": FEATURES,
        "hiperparametros": {k: v for k, v in HIPERPARAMETROS.items() if k != "n_jobs"},
        "base": "sintetica" if sintetica else "real",
        "versoes": {"scikit-learn": sklearn.__version__, "numpy": np.__version__},
        "alvo": (
            f"Nível do próximo ciclo: alto se a contagem passar {LIMIAR_RISCO_ALTO}× a média dos "
            f"{JANELA_HISTORICO_CICLOS} ciclos anteriores do bairro, médio acima de {LIMIAR_RISCO_MEDIO}×, baixo no resto"
        ),
        "dados": {
            "treinado": modelo is not None,
            "exemplos": modelo.n_exemplos if modelo else 0,
            "distribuicao_classes": modelo.distribuicao if modelo else {},
            "bairros_com_historico": modelo.bairros_com_historico if modelo else 0,
            "bairros_no_sistema": len(series),
            "ciclos": len(ciclos),
        },
        "importancias": (
            {n: float(v) for n, v in zip(FEATURES, modelo.rf.feature_importances_)} if modelo else {}
        ),
        "avaliacao": avaliacao,
        "avisos": avisos,
    }
