"""Núcleo do "Modelo Preditivo Semanal".

Importante (leia antes de mexer): isto NÃO é um modelo de machine learning treinado.
É uma regra estatística explicável -- razão entre a contagem do ciclo atual e a média
dos últimos N ciclos do mesmo bairro. A escolha é deliberada pro MVP de 1 mês:

  1. Ainda não existe dataset histórico real (ver README) -- treinar qualquer coisa
     agora seria ilusão de progresso.
  2. Mesmo com dado real, um ano inteiro de coleta são só 24 ciclos por bairro --
     pouco pra um modelo estatístico/ML de série temporal robusto.
  3. Uma regra explicável é o que dá pra um supervisor de distrito confiar e agir
     sem precisar entender a matemática por trás.

Cruzar com dado climático e um modelo preditivo "de verdade" ficam documentados
como próximo passo (ver README), não implementados aqui.
"""
from statistics import mean

from sqlalchemy import func
from sqlalchemy.orm import Session

from coleta import models as coleta_models
from coleta import service as coleta_service
from previsao import models as previsao_models
from previsao.models import NivelRisco, StatusAlerta
from shared.config import (
    JANELA_HISTORICO_CICLOS,
    LIMIAR_RISCO_ALTO,
    LIMIAR_RISCO_MEDIO,
    MIN_CICLOS_HISTORICO,
)


def _classificar(contagem_atual: int, media_historica: float) -> tuple[NivelRisco, float | None]:
    """A regra em si: razão entre o ciclo atual e a média histórica -> nível de risco."""
    if media_historica == 0:
        # Sem razão numérica possível (divisão por zero). Histórico zerado e ovo
        # aparecendo agora é sinal forte mesmo assim.
        return (NivelRisco.ALTO if contagem_atual > 0 else NivelRisco.BAIXO), None

    razao = contagem_atual / media_historica
    if razao > LIMIAR_RISCO_ALTO:
        return NivelRisco.ALTO, razao
    if razao > LIMIAR_RISCO_MEDIO:
        return NivelRisco.MEDIO, razao
    return NivelRisco.BAIXO, razao


def calcular_risco_bairro(
    db: Session, bairro: coleta_models.Bairro, ciclo_atual: coleta_models.Ciclo
) -> previsao_models.RiscoBairro:
    contagem_atual = coleta_service.contagem_por_bairro_e_ciclo(db, bairro.id, ciclo_atual.id)
    anteriores = coleta_service.ciclos_anteriores_com_coleta(db, bairro.id, ciclo_atual, JANELA_HISTORICO_CICLOS)

    if len(anteriores) >= MIN_CICLOS_HISTORICO:
        media_historica = mean(
            coleta_service.contagem_por_bairro_e_ciclo(db, bairro.id, c.id) for c in anteriores
        )
        nivel, razao = _classificar(contagem_atual, media_historica)
    else:
        media_historica, razao, nivel = None, None, NivelRisco.INDISPONIVEL

    registro = previsao_models.RiscoBairro(
        bairro_id=bairro.id,
        ciclo_id=ciclo_atual.id,
        contagem_atual=contagem_atual,
        media_historica=media_historica,
        ciclos_considerados=len(anteriores),
        razao=razao,
        nivel_risco=nivel,
    )
    db.add(registro)
    db.flush()

    if nivel is NivelRisco.ALTO:
        _abrir_alerta_se_inexistente(db, bairro, registro)

    return registro


def _abrir_alerta_se_inexistente(
    db: Session, bairro: coleta_models.Bairro, risco: previsao_models.RiscoBairro
) -> None:
    # recalcular_todos_os_bairros pode rodar várias vezes pro mesmo ciclo (job
    # semanal + disparo manual de demo) -- sem esta checagem, cada rodada
    # duplicaria o alerta enquanto o bairro continuasse em risco alto.
    ja_existe = (
        db.query(previsao_models.Alerta)
        .filter_by(bairro_id=bairro.id, ciclo_id=risco.ciclo_id)
        .first()
    )
    if ja_existe is not None:
        return

    db.add(
        previsao_models.Alerta(
            bairro_id=bairro.id,
            distrito_id=bairro.distrito_id,
            ciclo_id=risco.ciclo_id,
            contagem_atual=risco.contagem_atual,
            media_historica=risco.media_historica or 0.0,
            razao=risco.razao or 0.0,
        )
    )


def recalcular_todos_os_bairros(db: Session) -> list[previsao_models.RiscoBairro]:
    """Chamado pelo job semanal (scheduler.py) e pelo endpoint manual /previsao/recalcular.

    Roda sobre o ciclo mais recente que tiver dado de coleta -- não espera o
    calendário do ciclo (~15 dias), porque a ideia é que a projeção seja
    recalculada toda semana com o que houver de mais atual."""
    ciclo_atual = coleta_service.ciclo_mais_recente(db)
    if ciclo_atual is None:
        return []

    resultados = [
        calcular_risco_bairro(db, bairro, ciclo_atual) for bairro in coleta_service.listar_bairros(db)
    ]
    db.commit()
    for r in resultados:
        db.refresh(r)
    return resultados


def listar_risco_mais_recente(db: Session) -> list[previsao_models.RiscoBairro]:
    """Para cada bairro, o cálculo de risco mais recente já feito (não recalcula)."""
    ultimo_por_bairro = (
        db.query(func.max(previsao_models.RiscoBairro.id))
        .group_by(previsao_models.RiscoBairro.bairro_id)
    )
    return (
        db.query(previsao_models.RiscoBairro)
        .filter(previsao_models.RiscoBairro.id.in_(ultimo_por_bairro))
        .all()
    )


def listar_alertas(
    db: Session, distrito_id: int | None = None, incluir_resolvidos: bool = False
) -> list[previsao_models.Alerta]:
    query = db.query(previsao_models.Alerta)
    if distrito_id:
        query = query.filter(previsao_models.Alerta.distrito_id == distrito_id)
    if not incluir_resolvidos:
        query = query.filter(previsao_models.Alerta.status != StatusAlerta.RESOLVIDO)
    return query.order_by(previsao_models.Alerta.criado_em.desc()).all()


def marcar_status_alerta(
    db: Session, alerta_id: int, novo_status: StatusAlerta
) -> previsao_models.Alerta | None:
    alerta = db.get(previsao_models.Alerta, alerta_id)
    if alerta is None:
        return None
    alerta.status = novo_status
    db.commit()
    db.refresh(alerta)
    return alerta
