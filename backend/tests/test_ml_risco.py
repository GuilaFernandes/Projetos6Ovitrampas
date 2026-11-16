"""Modelo de risco (Random Forest, ml/risco_rf.py): exemplos sem vazamento, treino, avaliação
temporal e a tela de qualidade. Usa séries sintéticas com semente fixa (resultado sempre igual)."""
from datetime import date, timedelta

import numpy as np
import pytest

from ml import risco_rf as R
from tests.conftest import criar_bairro, criar_ciclo, registrar_contagem
from tests.helpers import entrar_como


def serie_sintetica(n_bairros=6, n_ciclos=24, semente=1):
    """{bairro_id: [(numero, início, total)]}: ruído em volta de uma média, com alguns picos."""
    rng = np.random.default_rng(semente)
    series = {}
    for b in range(1, n_bairros + 1):
        base = 100 * b
        linhas = []
        for c in range(1, n_ciclos + 1):
            pico = 2.2 if rng.random() < 0.12 else 1.0
            total = int(max(0, rng.normal(base, base * 0.2)) * pico)
            linhas.append((c, date(2020, 1, 1) + timedelta(days=15 * (c - 1)), total))
        series[b] = linhas
    return series


@pytest.fixture(autouse=True)
def _limpa_cache():
    R.reiniciar()
    yield
    R.reiniciar()


# ---------------------------------------------------------------- exemplos
def test_gabarito_segue_os_limiares_do_projeto():
    assert R.rotular(10, [10, 10, 10]) == 0  # razão 1,0: ainda baixo
    assert R.rotular(11, [10, 10, 10]) == 1
    assert R.rotular(15, [10, 10, 10]) == 1  # razão 1,5: ainda médio
    assert R.rotular(16, [10, 10, 10]) == 2
    assert R.rotular(5, [0, 0, 0]) == 2 and R.rotular(0, [0, 0, 0]) == 0


def test_entradas_usam_so_o_passado_e_a_ordem_importa():
    e = R.montar_entradas([10, 20, 30, 40], mes=5)
    nomes = dict(zip(R.FEATURES, e))
    assert nomes["lag1"] == 40 and nomes["lag2"] == 30 and nomes["media_movel_3"] == 30
    assert nomes["tendencia"] == 10 and nomes["mes"] == 5
    assert nomes["media_6"] == 25 and nomes["lag1_rel"] == pytest.approx(40 / 25)


def test_sem_vazamento_o_valor_do_ciclo_previsto_nao_entra_nas_entradas():
    """Mexer no total do ciclo que se quer prever não pode mudar a entrada daquele exemplo."""
    s = serie_sintetica(n_bairros=1, n_ciclos=10)
    X1, y1, _, _ = R.montar_exemplos(s)
    mexida = {1: [(n, i, t + (5000 if n == 8 else 0)) for n, i, t in s[1]]}
    X2, y2, nums, _ = R.montar_exemplos(mexida)
    linha8 = list(nums).index(8)
    assert np.array_equal(X1[linha8], X2[linha8])  # a entrada do ciclo 8 não vê o próprio ciclo 8
    linha9 = list(nums).index(9)
    assert not np.array_equal(X1[linha9], X2[linha9])  # mas o ciclo 9 enxerga o 8 como passado


def test_exemplos_exigem_historico_minimo():
    s = {1: serie_sintetica(1, 6)[1]}
    X, y, nums, _ = R.montar_exemplos(s)
    assert len(y) == 3 and nums.min() == 4  # 6 ciclos -> prevê do 4º em diante


# ---------------------------------------------------------------- treino
def test_base_pequena_demais_nao_treina():
    assert R.treinar(serie_sintetica(2, 8)) is None
    assert R.obter_modelo({}) is None


def test_treina_preve_e_e_deterministico():
    s = serie_sintetica()
    m1, m2 = R.treinar(s), R.treinar(s)
    assert m1.n_exemplos == 6 * 21 and m1.bairros_com_historico == 6
    totais = [t for _, _, t in s[3]][:20]
    a, b = m1.prever(totais, 6), m2.prever(totais, 6)
    assert a == b and a[0] in R.NOMES and 0 <= a[1] <= 1


def test_modelo_so_e_retreinado_quando_os_dados_mudam(monkeypatch):
    chamadas = []
    original = R.treinar
    monkeypatch.setattr(R, "treinar", lambda s: chamadas.append(1) or original(s))
    s = serie_sintetica()
    R.obter_modelo(s)
    R.obter_modelo(s)
    assert len(chamadas) == 1
    s2 = {k: list(v) for k, v in s.items()}
    s2[1].append((25, date(2021, 1, 1), 150))
    R.obter_modelo(s2)
    assert len(chamadas) == 2


# ---------------------------------------------------------------- avaliação
def test_avaliacao_walk_forward_devolve_metricas_validas():
    a = R.avaliar(serie_sintetica())
    assert a["disponivel"] and a["previsoes"] > 0
    for k in ("acerto_geral", "f1_macro", "recall_alto", "precisao_alto"):
        assert 0 <= a[k] <= 1
    assert a["auc_alto"] is None or 0 <= a["auc_alto"] <= 1


def test_avaliacao_nunca_treina_com_o_futuro(monkeypatch):
    """Em cada passo, tudo que entra no treino é de ciclos ANTERIORES ao previsto."""
    vistos = []
    original_fit = R.RandomForestClassifier.fit

    def espia(self, X, y, *a, **k):
        vistos.append(len(y))
        return original_fit(self, X, y, *a, **k)

    monkeypatch.setattr(R.RandomForestClassifier, "fit", espia)
    R.avaliar(serie_sintetica())
    assert vistos == sorted(vistos) and len(set(vistos)) == len(vistos)  # cresce a cada ciclo, nunca olha pra frente


def test_avaliacao_sem_dados_suficientes_diz_o_motivo():
    a = R.avaliar(serie_sintetica(1, 6))
    assert a["disponivel"] is False and "exemplos" in a["motivo"]


def test_descricao_avisa_quando_ha_poucos_bairros():
    d = R.descrever(serie_sintetica(6, 24))
    assert d["dados"]["treinado"] and d["dados"]["bairros_com_historico"] == 6
    assert any("bairros têm histórico longo" in a for a in d["avisos"])
    assert set(d["importancias"]) == set(R.FEATURES) and sum(d["importancias"].values()) == pytest.approx(1)


# ---------------------------------------------------------------- endpoint e integração
def test_endpoint_modelo_risco_exige_login(cliente):
    assert cliente.get("/dashboard/modelo-risco").status_code == 401


def test_endpoint_modelo_risco_sem_dados_nao_quebra(cliente, sessao_db):
    entrar_como(cliente, sessao_db, "gestor")
    r = cliente.get("/dashboard/modelo-risco")
    assert r.status_code == 200
    corpo = r.json()
    assert corpo["dados"]["treinado"] is False and corpo["avisos"] and corpo["avaliacao"]["disponivel"] is False


def test_recalcular_com_historico_suficiente_usa_o_modelo_de_verdade(cliente, sessao_db):
    """Ponta a ponta com o Random Forest real: 6 bairros × 20 ciclos -> níveis previstos + chance de alto."""
    rng = np.random.default_rng(3)
    ciclos = [criar_ciclo(sessao_db, n) for n in range(1, 21)]
    for b in range(1, 7):
        bairro, arm = criar_bairro(sessao_db, f"B{b}", "DS1")
        for c in ciclos:
            registrar_contagem(sessao_db, arm, c, int(rng.normal(100 * b, 20 * b)))
    sessao_db.commit()
    _, h = entrar_como(cliente, sessao_db, "analista")

    assert cliente.post("/previsao/recalcular", headers=h).json() == {"bairros_recalculados": 6}
    riscos = cliente.get("/dashboard/risco-por-bairro").json()
    assert len(riscos) == 6
    for r in riscos:
        assert r["nivel_risco"] in ("baixo", "medio", "alto") and 0 <= r["prob_alto"] <= 1
    info = cliente.get("/dashboard/modelo-risco").json()
    assert info["dados"]["exemplos"] == 6 * 17 and info["avaliacao"]["disponivel"]

