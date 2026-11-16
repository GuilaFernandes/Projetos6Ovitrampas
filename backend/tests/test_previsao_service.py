"""Cálculo de risco por bairro (previsao/service.py) com o modelo de machine learning.

O NÍVEL vem do modelo (aqui trocado por um de mentira, pra testar só a regra de negócio em volta:
histórico mínimo, alerta, dedupe, janela). Já a média e a razão são só informação e continuam
exatas. A conta de "como o ciclo realmente ficou" (`avaliar_risco`) tem seus limites testados no fim.
"""
from datetime import timedelta

from previsao import models as previsao_models
from previsao.service import avaliar_risco, calcular_risco_bairro
from shared.config import (
    JANELA_HISTORICO_CICLOS,
    LIMIAR_RISCO_ALTO,
    LIMIAR_RISCO_MEDIO,
    MIN_CICLOS_HISTORICO,
)

from tests.conftest import criar_bairro, criar_ciclo, registrar_contagem
from tests.helpers import ModeloFalso


def _preencher_historico(db, armadilha, quantidade, contagem_por_ciclo, numero_inicial=1):
    """Cria `quantidade` ciclos anteriores com uma contagem fixa (ou lista) e
    retorna o próximo ciclo (o "atual"), ainda sem coleta registrada."""
    if isinstance(contagem_por_ciclo, int):
        contagem_por_ciclo = [contagem_por_ciclo] * quantidade

    for i in range(quantidade):
        ciclo = criar_ciclo(db, numero_inicial + i)
        registrar_contagem(db, armadilha, ciclo, contagem_por_ciclo[i])

    return criar_ciclo(db, numero_inicial + quantidade)


def test_historico_insuficiente_fica_indisponivel_mesmo_com_modelo(db):
    bairro, armadilha = criar_bairro(db)
    # um a menos que o mínimo exigido -- deve recusar a calcular um risco.
    ciclo_atual = _preencher_historico(db, armadilha, MIN_CICLOS_HISTORICO - 1, contagem_por_ciclo=10)
    registrar_contagem(db, armadilha, ciclo_atual, 50)

    resultado = calcular_risco_bairro(db, bairro, ciclo_atual, ModeloFalso("alto"))

    assert resultado.nivel_risco == "indisponivel" and resultado.prob_alto is None
    assert resultado.media_historica is None and resultado.razao is None
    assert db.query(previsao_models.Alerta).count() == 0


def test_no_minimo_de_historico_o_nivel_vem_do_modelo_com_a_chance_de_alto(db):
    bairro, armadilha = criar_bairro(db)
    ciclo_atual = _preencher_historico(db, armadilha, MIN_CICLOS_HISTORICO, contagem_por_ciclo=10)
    registrar_contagem(db, armadilha, ciclo_atual, 10)

    resultado = calcular_risco_bairro(db, bairro, ciclo_atual, ModeloFalso("medio", 0.31))

    assert resultado.nivel_risco == "medio" and resultado.prob_alto == 0.31
    assert resultado.media_historica == 10 and resultado.razao == 1.0  # informação continua exata
    assert resultado.ciclos_considerados == MIN_CICLOS_HISTORICO


def test_o_nivel_nao_vem_mais_da_razao(db):
    """Contagem 10x a média, mas o modelo diz 'baixo': quem decide é o modelo."""
    bairro, armadilha = criar_bairro(db)
    ciclo_atual = _preencher_historico(db, armadilha, MIN_CICLOS_HISTORICO, contagem_por_ciclo=10)
    registrar_contagem(db, armadilha, ciclo_atual, 100)

    resultado = calcular_risco_bairro(db, bairro, ciclo_atual, ModeloFalso("baixo", 0.05))

    assert resultado.razao == 10.0 and resultado.nivel_risco == "baixo"
    assert db.query(previsao_models.Alerta).count() == 0


def test_sem_modelo_treinavel_fica_indisponivel_mas_mostra_media_e_razao(db):
    """Base pequena demais pra treinar (modelo None): nunca inventa nível."""
    bairro, armadilha = criar_bairro(db)
    ciclo_atual = _preencher_historico(db, armadilha, MIN_CICLOS_HISTORICO, contagem_por_ciclo=10)
    registrar_contagem(db, armadilha, ciclo_atual, 30)

    resultado = calcular_risco_bairro(db, bairro, ciclo_atual, modelo=None)

    assert resultado.nivel_risco == "indisponivel" and resultado.prob_alto is None
    assert resultado.media_historica == 10 and resultado.razao == 3.0
    assert db.query(previsao_models.Alerta).count() == 0


def test_modelo_prever_alto_dispara_alerta(db):
    bairro, armadilha = criar_bairro(db)
    ciclo_atual = _preencher_historico(db, armadilha, MIN_CICLOS_HISTORICO, contagem_por_ciclo=10)
    registrar_contagem(db, armadilha, ciclo_atual, 25)

    resultado = calcular_risco_bairro(db, bairro, ciclo_atual, ModeloFalso("alto", 0.7))
    db.flush()  # alerta só é commitado pelo chamador (recalcular_todos_os_bairros); flush basta pro teste ver a linha

    assert resultado.nivel_risco == "alto" and resultado.prob_alto == 0.7
    alertas = db.query(previsao_models.Alerta).all()
    assert len(alertas) == 1
    assert alertas[0].bairro_id == bairro.id and alertas[0].distrito_id == bairro.distrito_id
    assert alertas[0].status == "novo" and alertas[0].contagem_atual == 25 and alertas[0].razao == 2.5


def test_media_zero_nao_quebra_o_alerta(db):
    """Média histórica 0: razão fica None (sem divisão por zero) e o alerta grava 0,0."""
    bairro, armadilha = criar_bairro(db)
    ciclo_atual = _preencher_historico(db, armadilha, MIN_CICLOS_HISTORICO, contagem_por_ciclo=0)
    registrar_contagem(db, armadilha, ciclo_atual, 5)

    resultado = calcular_risco_bairro(db, bairro, ciclo_atual, ModeloFalso("alto"))
    db.flush()

    assert resultado.media_historica == 0 and resultado.razao is None
    assert db.query(previsao_models.Alerta).one().razao == 0.0


def test_nivel_medio_ou_baixo_nao_abre_alerta(db):
    bairro, armadilha = criar_bairro(db)
    ciclo_atual = _preencher_historico(db, armadilha, MIN_CICLOS_HISTORICO, contagem_por_ciclo=10)
    registrar_contagem(db, armadilha, ciclo_atual, 10)

    for nivel in ("baixo", "medio"):
        calcular_risco_bairro(db, bairro, ciclo_atual, ModeloFalso(nivel))
    db.flush()

    assert db.query(previsao_models.Alerta).count() == 0


def test_recalcular_o_mesmo_ciclo_varias_vezes_nao_duplica_alerta(db):
    """/previsao/recalcular é feito pra ser chamado várias vezes pro mesmo ciclo
    (job semanal + disparo manual de demo) -- sem dedupe, cada chamada extra
    criaria mais um alerta idêntico enquanto o bairro seguisse em risco alto."""
    bairro, armadilha = criar_bairro(db)
    ciclo_atual = _preencher_historico(db, armadilha, MIN_CICLOS_HISTORICO, contagem_por_ciclo=10)
    registrar_contagem(db, armadilha, ciclo_atual, 30)

    calcular_risco_bairro(db, bairro, ciclo_atual, ModeloFalso("alto"))
    db.commit()
    calcular_risco_bairro(db, bairro, ciclo_atual, ModeloFalso("alto"))
    db.commit()

    assert db.query(previsao_models.Alerta).filter_by(bairro_id=bairro.id, ciclo_id=ciclo_atual.id).count() == 1


def test_janela_historico_ignora_ciclos_mais_antigos_que_a_janela(db):
    bairro, armadilha = criar_bairro(db)
    # um ciclo bem antigo, fora da janela, com contagem alta -- não pode
    # puxar a média histórica pra cima.
    ciclo_fora_da_janela = criar_ciclo(db, 1)
    registrar_contagem(db, armadilha, ciclo_fora_da_janela, 1000)

    ciclo_atual = _preencher_historico(
        db, armadilha, JANELA_HISTORICO_CICLOS, contagem_por_ciclo=10, numero_inicial=2
    )
    registrar_contagem(db, armadilha, ciclo_atual, 10)

    resultado = calcular_risco_bairro(db, bairro, ciclo_atual, ModeloFalso("baixo"))

    assert resultado.ciclos_considerados == JANELA_HISTORICO_CICLOS
    assert resultado.media_historica == 10


def test_o_modelo_recebe_so_o_passado_em_ordem_cronologica(db):
    """O que o modelo vê: totais dos ciclos anteriores (do mais antigo ao mais novo) + o atual."""
    visto = {}

    class Espiao:
        def prever(self, totais, mes):
            visto["totais"], visto["mes"] = totais, mes
            return "baixo", 0.1

    bairro, armadilha = criar_bairro(db)
    ciclo_atual = _preencher_historico(db, armadilha, 4, contagem_por_ciclo=[1, 2, 3, 4])
    registrar_contagem(db, armadilha, ciclo_atual, 5)

    calcular_risco_bairro(db, bairro, ciclo_atual, Espiao())

    assert visto["totais"] == [1, 2, 3, 4, 5]
    assert visto["mes"] == (ciclo_atual.data_fim + timedelta(days=1)).month  # mês do ciclo que vem


# ------------------------------------------------------------ "como o ciclo realmente ficou"
def test_observado_historico_insuficiente_e_indisponivel():
    assert avaliar_risco(50, [10] * (MIN_CICLOS_HISTORICO - 1))[2].value == "indisponivel"


def test_observado_limiares_sao_estritos():
    media = 10
    nivel = lambda contagem: avaliar_risco(contagem, [media] * MIN_CICLOS_HISTORICO)[2].value  # noqa: E731
    assert nivel(int(media * LIMIAR_RISCO_MEDIO)) == "baixo"  # == limiar médio ainda é baixo
    assert nivel(media + 1) == "medio"
    assert nivel(int(media * LIMIAR_RISCO_ALTO)) == "medio"  # == limiar alto ainda é médio
    assert nivel(int(media * LIMIAR_RISCO_ALTO) + 1) == "alto"


def test_observado_media_zero():
    assert avaliar_risco(5, [0, 0, 0])[2].value == "alto" and avaliar_risco(5, [0, 0, 0])[1] is None
    assert avaliar_risco(0, [0, 0, 0])[2].value == "baixo"
