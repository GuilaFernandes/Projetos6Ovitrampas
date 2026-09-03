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

from sqlalchemy.orm import Session

from coleta import models as coleta_models
from coleta import service as coleta_service
from previsao import models as previsao_models
from shared.config import (
    JANELA_HISTORICO_CICLOS,
    LIMIAR_RISCO_ALTO,
    LIMIAR_RISCO_MEDIO,
    MIN_CICLOS_HISTORICO,
)


def calcular_risco_bairro(
    db: Session, bairro: coleta_models.Bairro, ciclo_atual: coleta_models.Ciclo
) -> previsao_models.RiscoBairro:
    contagem_atual = coleta_service.contagem_por_bairro_e_ciclo(db, bairro.id, ciclo_atual.id)
    anteriores = coleta_service.ciclos_anteriores(db, ciclo_atual, JANELA_HISTORICO_CICLOS)

    media_historica = None
    razao = None
    nivel = "indisponivel"

    if len(anteriores) >= MIN_CICLOS_HISTORICO:
        contagens = [coleta_service.contagem_por_bairro_e_ciclo(db, bairro.id, c.id) for c in anteriores]
        media_historica = mean(contagens)
        if media_historica > 0:
            razao = contagem_atual / media_historica
            if razao > LIMIAR_RISCO_ALTO:
                nivel = "alto"
            elif razao > LIMIAR_RISCO_MEDIO:
                nivel = "medio"
            else:
                nivel = "baixo"
        elif contagem_atual > 0:
            # histórico zerado e apareceu ovo agora: sinal forte, mesmo sem razão numérica.
            nivel = "alto"
        else:
            nivel = "baixo"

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

    if nivel == "alto":
        # recalcular_todos_os_bairros pode rodar várias vezes pro mesmo ciclo
        # (job semanal + disparo manual de demo) -- sem isso, cada rodada
        # duplicaria o alerta enquanto o bairro continuar em risco alto.
        ja_existe = (
            db.query(previsao_models.Alerta)
            .filter_by(bairro_id=bairro.id, ciclo_id=ciclo_atual.id)
            .first()
        )
        if ja_existe is None:
            alerta = previsao_models.Alerta(
                bairro_id=bairro.id,
                distrito_id=bairro.distrito_id,
                ciclo_id=ciclo_atual.id,
                contagem_atual=contagem_atual,
                media_historica=media_historica or 0.0,
                razao=razao or 0.0,
                status="novo",
            )
            db.add(alerta)

    return registro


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
    subq = (
        db.query(
            previsao_models.RiscoBairro.bairro_id,
            previsao_models.RiscoBairro.id,
        )
        .order_by(previsao_models.RiscoBairro.bairro_id, previsao_models.RiscoBairro.calculado_em.desc())
        .all()
    )
    ultimos_ids: dict[int, int] = {}
    for bairro_id, risco_id in subq:
        ultimos_ids.setdefault(bairro_id, risco_id)
    if not ultimos_ids:
        return []
    return (
        db.query(previsao_models.RiscoBairro)
        .filter(previsao_models.RiscoBairro.id.in_(ultimos_ids.values()))
        .all()
    )


def listar_alertas(db: Session, status: str | None = None, distrito_id: int | None = None):
    query = db.query(previsao_models.Alerta)
    if status:
        query = query.filter(previsao_models.Alerta.status == status)
    if distrito_id:
        query = query.filter(previsao_models.Alerta.distrito_id == distrito_id)
    return query.order_by(previsao_models.Alerta.criado_em.desc()).all()


def marcar_status_alerta(db: Session, alerta_id: int, novo_status: str) -> previsao_models.Alerta | None:
    alerta = db.query(previsao_models.Alerta).get(alerta_id)
    if alerta is None:
        return None
    alerta.status = novo_status
    db.commit()
    db.refresh(alerta)
    return alerta
