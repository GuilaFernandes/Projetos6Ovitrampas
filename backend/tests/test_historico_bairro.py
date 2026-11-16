"""Histórico por bairro: série por ciclo, média por armadilha e o risco "de época"."""
import pytest

from coleta import models as coleta_models
from previsao import service as previsao_service
from shared.config import JANELA_HISTORICO_CICLOS, MIN_CICLOS_HISTORICO
from tests.conftest import criar_bairro, criar_ciclo, registrar_contagem
from tests.helpers import entrar_como


def popular(db, totais, nome="CENTRO"):
    """Cria um bairro com 2 armadilhas e um ciclo por item de `totais` (None = bairro sem coleta no ciclo)."""
    bairro, arm1 = criar_bairro(db, nome)
    arm2 = coleta_models.Armadilha(codigo=f"{nome}-ARM2", bairro_id=bairro.id)
    db.add(arm2)
    db.flush()
    for i, total in enumerate(totais, start=1):
        ciclo = criar_ciclo(db, i)
        if total is None:
            continue
        registrar_contagem(db, arm1, ciclo, total - total // 2)  # divide o total entre as 2 armadilhas
        registrar_contagem(db, arm2, ciclo, total // 2)
    db.commit()
    return bairro


# ------------------------------------------------------------ função pura (a regra de risco)
def test_avaliar_risco_sem_historico_suficiente_e_indisponivel():
    media, razao, nivel = previsao_service.avaliar_risco(50, [10] * (MIN_CICLOS_HISTORICO - 1))
    assert (media, razao, nivel.value) == (None, None, "indisponivel")


@pytest.mark.parametrize("atual, nivel", [(10, "baixo"), (11, "medio"), (15, "medio"), (16, "alto")])
def test_avaliar_risco_aplica_os_limiares(atual, nivel):
    assert previsao_service.avaliar_risco(atual, [10, 10, 10])[2].value == nivel


def test_historico_risco_usa_so_a_janela_de_ciclos_anteriores():
    totais = [1000] + [10] * JANELA_HISTORICO_CICLOS + [10]
    saida = previsao_service.historico_risco(totais)
    # o pico de 1000 já saiu da janela quando chega no último ciclo
    assert saida[-1]["media_historica"] == 10 and saida[-1]["ciclos_considerados"] == JANELA_HISTORICO_CICLOS
    assert saida[0]["nivel_risco"] == "indisponivel"


def test_historico_do_ultimo_ciclo_bate_com_a_media_e_a_razao_do_calculo_oficial(db):
    """Uma conta só: a média e a razão que o gráfico mostra pro ciclo mais recente SÃO as do cálculo
    oficial. (O nível previsto vem do modelo de ML; o gráfico mostra o nível OBSERVADO.)"""
    bairro = popular(db, [10, 12, 9, 11, 40, 8, 30])
    ultimo = previsao_service.coleta_service.ciclo_mais_recente(db)
    oficial = previsao_service.calcular_risco_bairro(db, bairro, ultimo, modelo=None)
    reconstruido = previsao_service.historico_risco([t for _, t, _ in previsao_service.coleta_service.serie_historica_bairro(db, bairro.id)])[-1]
    assert reconstruido["nivel_risco"] == "alto"  # 30 contra a média 14 (razão 2,1): como o ciclo realmente ficou
    assert reconstruido["media_historica"] == pytest.approx(oficial.media_historica)
    assert reconstruido["razao"] == pytest.approx(oficial.razao)
    assert reconstruido["ciclos_considerados"] == oficial.ciclos_considerados


# ------------------------------------------------------------ endpoint
def test_bairro_inexistente_da_404(cliente, sessao_db):
    entrar_como(cliente, sessao_db, "gestor")
    assert cliente.get("/dashboard/historico-bairro?bairro_id=999").status_code == 404


def test_historico_devolve_serie_media_por_armadilha_e_resumo(cliente, sessao_db):
    bairro = popular(sessao_db, [10, 20, 30, 60])
    entrar_como(cliente, sessao_db, "gestor")
    corpo = cliente.get(f"/dashboard/historico-bairro?bairro_id={bairro.id}").json()

    assert corpo["bairro"] == {"id": bairro.id, "nome": "CENTRO", "distrito_id": bairro.distrito_id, "armadilhas_cadastradas": 2}
    serie = corpo["serie"]
    assert [s["total"] for s in serie] == [10, 20, 30, 60]
    assert [s["ciclo_numero"] for s in serie] == [1, 2, 3, 4]
    assert all(s["armadilhas_coletadas"] == 2 for s in serie)
    assert serie[3]["media_por_armadilha"] == 30.0
    # 4º ciclo: média dos 3 anteriores = 20 -> razão 3.0 -> alto; os 3 primeiros não têm histórico
    assert [s["nivel_risco"] for s in serie] == ["indisponivel", "indisponivel", "indisponivel", "alto"]
    assert serie[3]["media_historica"] == 20 and serie[3]["razao"] == 3.0

    r = corpo["resumo"]
    assert r["ciclos_com_dado"] == 4 and r["total_acumulado"] == 120 and r["media_por_ciclo"] == 30.0
    assert r["pico"]["total"] == 60 and r["pico"]["ciclo_numero"] == 4
    assert r["ultimo"]["nivel_risco"] == "alto" and r["variacao_vs_anterior_pct"] == 100.0
    assert r["ciclos_em_risco_alto"] == 1


def test_ciclos_sem_coleta_do_bairro_ficam_fora_da_serie(cliente, sessao_db):
    bairro = popular(sessao_db, [10, None, 20, None, 30])
    entrar_como(cliente, sessao_db, "gestor")
    serie = cliente.get(f"/dashboard/historico-bairro?bairro_id={bairro.id}").json()["serie"]
    assert [(s["ciclo_numero"], s["total"]) for s in serie] == [(1, 10), (3, 20), (5, 30)]


def test_bairro_sem_nenhuma_coleta_devolve_serie_vazia_e_resumo_nulo(cliente, sessao_db):
    bairro, _ = criar_bairro(sessao_db, "VAZIO")
    sessao_db.commit()
    entrar_como(cliente, sessao_db, "gestor")
    corpo = cliente.get(f"/dashboard/historico-bairro?bairro_id={bairro.id}").json()
    assert corpo["serie"] == [] and corpo["resumo"] is None


def test_variacao_nao_divide_por_zero(cliente, sessao_db):
    bairro = popular(sessao_db, [0, 7])
    entrar_como(cliente, sessao_db, "gestor")
    assert cliente.get(f"/dashboard/historico-bairro?bairro_id={bairro.id}").json()["resumo"]["variacao_vs_anterior_pct"] is None


def test_historico_exige_login(cliente, sessao_db):
    bairro = popular(sessao_db, [1, 2, 3])
    assert cliente.get(f"/dashboard/historico-bairro?bairro_id={bairro.id}").status_code == 401

