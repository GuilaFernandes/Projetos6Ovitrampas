"""Casos de borda do "Modelo Preditivo Semanal" (previsao/service.py).

Cobre exatamente os cenários que o próprio módulo promete não errar: nunca
inventar risco sem histórico suficiente, e os limiares de razão sendo
estritamente ">" (não ">="), como documentado em shared/config.py.
"""
from previsao import models as previsao_models
from previsao.service import calcular_risco_bairro
from shared.config import (
    JANELA_HISTORICO_CICLOS,
    LIMIAR_RISCO_ALTO,
    LIMIAR_RISCO_MEDIO,
    MIN_CICLOS_HISTORICO,
)

from tests.conftest import criar_bairro, criar_ciclo, registrar_contagem


def _preencher_historico(db, armadilha, quantidade, contagem_por_ciclo, numero_inicial=1):
    """Cria `quantidade` ciclos anteriores com uma contagem fixa (ou lista) e
    retorna o próximo ciclo (o "atual"), ainda sem coleta registrada."""
    if isinstance(contagem_por_ciclo, int):
        contagem_por_ciclo = [contagem_por_ciclo] * quantidade

    for i in range(quantidade):
        ciclo = criar_ciclo(db, numero_inicial + i)
        registrar_contagem(db, armadilha, ciclo, contagem_por_ciclo[i])

    return criar_ciclo(db, numero_inicial + quantidade)


def test_historico_insuficiente_fica_indisponivel(db):
    bairro, armadilha = criar_bairro(db)
    # um a menos que o mínimo exigido -- deve recusar a calcular um risco.
    ciclo_atual = _preencher_historico(db, armadilha, MIN_CICLOS_HISTORICO - 1, contagem_por_ciclo=10)
    registrar_contagem(db, armadilha, ciclo_atual, 50)

    resultado = calcular_risco_bairro(db, bairro, ciclo_atual)

    assert resultado.nivel_risco == "indisponivel"
    assert resultado.media_historica is None
    assert resultado.razao is None
    assert db.query(previsao_models.Alerta).count() == 0


def test_no_minimo_de_historico_ja_calcula(db):
    bairro, armadilha = criar_bairro(db)
    # exatamente o mínimo -- já deve ser suficiente pra calcular (não é "insuficiente").
    ciclo_atual = _preencher_historico(db, armadilha, MIN_CICLOS_HISTORICO, contagem_por_ciclo=10)
    registrar_contagem(db, armadilha, ciclo_atual, 10)

    resultado = calcular_risco_bairro(db, bairro, ciclo_atual)

    assert resultado.nivel_risco != "indisponivel"
    assert resultado.media_historica == 10
    assert resultado.ciclos_considerados == MIN_CICLOS_HISTORICO


def test_media_historica_zero_e_contagem_atual_positiva_vira_risco_alto(db):
    bairro, armadilha = criar_bairro(db)
    ciclo_atual = _preencher_historico(db, armadilha, MIN_CICLOS_HISTORICO, contagem_por_ciclo=0)
    registrar_contagem(db, armadilha, ciclo_atual, 5)

    resultado = calcular_risco_bairro(db, bairro, ciclo_atual)
    db.flush()  # alerta só é commitado pelo chamador (recalcular_todos_os_bairros); flush basta pro teste ver a linha

    assert resultado.media_historica == 0
    assert resultado.razao is None  # divisão por zero é evitada, não calculada
    assert resultado.nivel_risco == "alto"
    assert db.query(previsao_models.Alerta).count() == 1


def test_media_historica_zero_e_contagem_atual_zero_fica_baixo(db):
    bairro, armadilha = criar_bairro(db)
    ciclo_atual = _preencher_historico(db, armadilha, MIN_CICLOS_HISTORICO, contagem_por_ciclo=0)
    registrar_contagem(db, armadilha, ciclo_atual, 0)

    resultado = calcular_risco_bairro(db, bairro, ciclo_atual)

    assert resultado.nivel_risco == "baixo"
    assert db.query(previsao_models.Alerta).count() == 0


def test_razao_exatamente_no_limiar_medio_ainda_e_baixo(db):
    bairro, armadilha = criar_bairro(db)
    media = 10
    ciclo_atual = _preencher_historico(db, armadilha, MIN_CICLOS_HISTORICO, contagem_por_ciclo=media)
    # razao == LIMIAR_RISCO_MEDIO exatamente (o service usa ">", não ">=")
    registrar_contagem(db, armadilha, ciclo_atual, int(media * LIMIAR_RISCO_MEDIO))

    resultado = calcular_risco_bairro(db, bairro, ciclo_atual)

    assert resultado.razao == LIMIAR_RISCO_MEDIO
    assert resultado.nivel_risco == "baixo"


def test_razao_logo_acima_do_limiar_medio_vira_medio(db):
    bairro, armadilha = criar_bairro(db)
    media = 10
    ciclo_atual = _preencher_historico(db, armadilha, MIN_CICLOS_HISTORICO, contagem_por_ciclo=media)
    registrar_contagem(db, armadilha, ciclo_atual, media + 1)

    resultado = calcular_risco_bairro(db, bairro, ciclo_atual)

    assert resultado.razao > LIMIAR_RISCO_MEDIO
    assert resultado.nivel_risco == "medio"
    assert db.query(previsao_models.Alerta).count() == 0


def test_razao_exatamente_no_limiar_alto_fica_medio_e_nao_alerta(db):
    bairro, armadilha = criar_bairro(db)
    media = 10
    ciclo_atual = _preencher_historico(db, armadilha, MIN_CICLOS_HISTORICO, contagem_por_ciclo=media)
    # razao == LIMIAR_RISCO_ALTO exatamente -- ainda "medio", só quem passa
    # do limiar (">") vira "alto" e dispara alerta.
    registrar_contagem(db, armadilha, ciclo_atual, int(media * LIMIAR_RISCO_ALTO))

    resultado = calcular_risco_bairro(db, bairro, ciclo_atual)

    assert resultado.razao == LIMIAR_RISCO_ALTO
    assert resultado.nivel_risco == "medio"
    assert db.query(previsao_models.Alerta).count() == 0


def test_razao_acima_do_limiar_alto_dispara_alerta(db):
    bairro, armadilha = criar_bairro(db)
    media = 10
    ciclo_atual = _preencher_historico(db, armadilha, MIN_CICLOS_HISTORICO, contagem_por_ciclo=media)
    registrar_contagem(db, armadilha, ciclo_atual, media * LIMIAR_RISCO_ALTO * 2)

    resultado = calcular_risco_bairro(db, bairro, ciclo_atual)
    db.flush()  # alerta só é commitado pelo chamador (recalcular_todos_os_bairros); flush basta pro teste ver a linha

    assert resultado.nivel_risco == "alto"
    alertas = db.query(previsao_models.Alerta).all()
    assert len(alertas) == 1
    assert alertas[0].bairro_id == bairro.id
    assert alertas[0].distrito_id == bairro.distrito_id
    assert alertas[0].status == "novo"


def test_recalcular_o_mesmo_ciclo_varias_vezes_nao_duplica_alerta(db):
    """/previsao/recalcular é feito pra ser chamado várias vezes pro mesmo ciclo
    (job semanal + disparo manual de demo) -- sem dedupe, cada chamada extra
    criaria mais um alerta idêntico enquanto o bairro seguisse em risco alto."""
    bairro, armadilha = criar_bairro(db)
    media = 10
    ciclo_atual = _preencher_historico(db, armadilha, MIN_CICLOS_HISTORICO, contagem_por_ciclo=media)
    registrar_contagem(db, armadilha, ciclo_atual, media * LIMIAR_RISCO_ALTO * 2)

    calcular_risco_bairro(db, bairro, ciclo_atual)
    db.commit()
    calcular_risco_bairro(db, bairro, ciclo_atual)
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

    resultado = calcular_risco_bairro(db, bairro, ciclo_atual)

    assert resultado.ciclos_considerados == JANELA_HISTORICO_CICLOS
    assert resultado.media_historica == 10
