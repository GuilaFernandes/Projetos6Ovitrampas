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


def avaliar_risco(
    contagem_atual: int, totais_anteriores: list[int]
) -> tuple[float | None, float | None, NivelRisco]:
    """A regra inteira numa função pura: (média histórica, razão, nível) dado o total do
    ciclo atual e os totais dos ciclos anteriores JÁ restritos à janela. Usada tanto pelo
    cálculo oficial (abaixo) quanto pelo histórico por bairro -- uma regra só, sem cópia."""
    if len(totais_anteriores) >= MIN_CICLOS_HISTORICO:
        media_historica = mean(totais_anteriores)
        nivel, razao = _classificar(contagem_atual, media_historica)
        return media_historica, razao, nivel
    return None, None, NivelRisco.INDISPONIVEL


def historico_risco(totais_por_ciclo: list[int]) -> list[dict]:
    """Reconstrói, ciclo a ciclo, o que o modelo diria na época (sem gravar nada).

    `totais_por_ciclo` = total do bairro em cada ciclo COM coleta, em ordem cronológica.
    Para o ciclo i, o histórico são os até JANELA_HISTORICO_CICLOS ciclos imediatamente
    anteriores -- exatamente o que `calcular_risco_bairro` faz com ciclos_anteriores_com_coleta."""
    saida = []
    for i, atual in enumerate(totais_por_ciclo):
        anteriores = totais_por_ciclo[max(0, i - JANELA_HISTORICO_CICLOS):i]
        media, razao, nivel = avaliar_risco(atual, anteriores)
        saida.append(
            {"media_historica": media, "razao": razao, "nivel_risco": nivel.value, "ciclos_considerados": len(anteriores)}
        )
    return saida


def calcular_risco_bairro(
    db: Session, bairro: coleta_models.Bairro, ciclo_atual: coleta_models.Ciclo
) -> previsao_models.RiscoBairro:
    contagem_atual = coleta_service.contagem_por_bairro_e_ciclo(db, bairro.id, ciclo_atual.id)
    anteriores = coleta_service.ciclos_anteriores_com_coleta(db, bairro.id, ciclo_atual, JANELA_HISTORICO_CICLOS)

    media_historica, razao, nivel = avaliar_risco(
        contagem_atual,
        [coleta_service.contagem_por_bairro_e_ciclo(db, bairro.id, c.id) for c in anteriores],
    )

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

    Não espera o calendário do ciclo (~15 dias): a projeção é recalculada toda semana com o
    que houver de mais atual.

    Cada bairro é avaliado no SEU ciclo mais recente com coleta -- não no ciclo mais recente
    do sistema. Análises chegam parciais (um distrito de cada vez), e avaliar um bairro que
    não foi monitorado no último ciclo contra "0 ovos" o classificaria como risco baixo, o
    que é falso: sem coleta nova, vale a última avaliação possível dele (o frontend avisa
    quando ela é de um ciclo anterior ao mais recente). Bairro que nunca teve coleta entra
    como "indisponível" no ciclo mais recente."""
    ciclo_global = coleta_service.ciclo_mais_recente(db)
    if ciclo_global is None:
        return []

    resultados = []
    for bairro in coleta_service.listar_bairros(db):
        ciclo = coleta_service.ultimo_ciclo_com_coleta(db, bairro.id) or ciclo_global
        resultados.append(calcular_risco_bairro(db, bairro, ciclo))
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


def obter_alerta(db: Session, alerta_id: int) -> previsao_models.Alerta | None:
    return db.get(previsao_models.Alerta, alerta_id)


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
