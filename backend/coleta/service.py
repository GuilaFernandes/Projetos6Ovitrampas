"""Único ponto de escrita/leitura nas tabelas de coleta. `previsao` e `dashboard`
chamam estas funções -- nunca fazem query direto nos models de coleta."""
from datetime import date

from sqlalchemy import func
from sqlalchemy.orm import Session

from coleta import models

# Ciclo de monitoramento é ~15 dias; o maior que já apareceu nas planilhas reais fica
# bem abaixo disso. Passou de 62 dias é quase certamente erro de digitação na data.
DURACAO_MAX_CICLO_DIAS = 62
ANO_MIN, ANO_MAX = 2000, 2100


class ErroColeta(ValueError):
    """Regra de negócio violada (a rota converte em resposta HTTP com este `status`)."""

    def __init__(self, mensagem: str, status: int = 422):
        super().__init__(mensagem)
        self.status = status


def registrar_coleta(db: Session, armadilha_codigo: str, ciclo_numero: int, contagem_ovos: int) -> models.Coleta:
    armadilha = db.query(models.Armadilha).filter_by(codigo=armadilha_codigo).first()
    if armadilha is None:
        raise ValueError(f"armadilha '{armadilha_codigo}' não cadastrada")

    ciclo = db.query(models.Ciclo).filter_by(numero=ciclo_numero).first()
    if ciclo is None:
        raise ValueError(f"ciclo numero={ciclo_numero} não cadastrado")

    # É uma palheta por armadilha por ciclo: reenviar o registro corrige a contagem
    # em vez de inserir outra linha, que inflaria o total do bairro naquele ciclo.
    coleta = db.query(models.Coleta).filter_by(armadilha_id=armadilha.id, ciclo_id=ciclo.id).first()
    if coleta is None:
        coleta = models.Coleta(armadilha_id=armadilha.id, ciclo_id=ciclo.id, contagem_ovos=contagem_ovos)
        db.add(coleta)
    else:
        coleta.contagem_ovos = contagem_ovos

    db.commit()
    db.refresh(coleta)
    return coleta


def validar_janela_de_ciclo(data_inicio: date, data_fim: date) -> None:
    if not (ANO_MIN <= data_inicio.year <= ANO_MAX and ANO_MIN <= data_fim.year <= ANO_MAX):
        raise ErroColeta(f"As datas do ciclo precisam estar entre {ANO_MIN} e {ANO_MAX}.")
    if data_fim < data_inicio:
        raise ErroColeta("A data de fim do ciclo é anterior à de início.")
    if (data_fim - data_inicio).days > DURACAO_MAX_CICLO_DIAS:
        raise ErroColeta(f"Um ciclo não pode durar mais de {DURACAO_MAX_CICLO_DIAS} dias (confira as datas).")


def proximo_numero_de_ciclo(db: Session) -> int:
    ultimo = ciclo_mais_recente(db)
    return ultimo.numero + 1 if ultimo else 1


def validar_ciclo_novo_na_ordem(db: Session, data_inicio: date) -> None:
    """O modelo de risco usa a ORDEM dos ciclos (`numero`) pra decidir o que é "anterior".
    Por isso um ciclo novo nunca pode começar antes do mais recente já cadastrado."""
    ultimo = ciclo_mais_recente(db)
    if ultimo and data_inicio < ultimo.data_inicio:
        raise ErroColeta(
            f"Este ciclo começa antes do mais recente já cadastrado (nº {ultimo.numero}, início em "
            f"{ultimo.data_inicio.strftime('%d/%m/%Y')}). Ciclos novos precisam seguir a ordem cronológica."
        )


def criar_ciclo(db: Session, data_inicio: date, data_fim: date, numero: int | None = None) -> models.Ciclo:
    """Abre um ciclo novo (uma "nova análise"). `numero` é opcional: por padrão é o próximo da fila."""
    validar_janela_de_ciclo(data_inicio, data_fim)
    existente = db.query(models.Ciclo).filter_by(data_inicio=data_inicio, data_fim=data_fim).first()
    if existente:
        raise ErroColeta(f"Já existe o ciclo nº {existente.numero} com exatamente essas datas.", status=409)
    validar_ciclo_novo_na_ordem(db, data_inicio)

    proximo = proximo_numero_de_ciclo(db)
    if numero is None:
        numero = proximo
    elif db.query(models.Ciclo).filter_by(numero=numero).first():
        raise ErroColeta(f"Já existe um ciclo com o número {numero}.", status=409)
    elif numero < proximo:
        raise ErroColeta(f"O número precisa ser {proximo} ou maior (há ciclos mais recentes já cadastrados).")

    ciclo = models.Ciclo(numero=numero, data_inicio=data_inicio, data_fim=data_fim)
    db.add(ciclo)
    db.commit()
    db.refresh(ciclo)
    return ciclo


def obter_bairro(db: Session, bairro_id: int) -> models.Bairro | None:
    return db.get(models.Bairro, bairro_id)


def contar_armadilhas_do_bairro(db: Session, bairro_id: int) -> int:
    return db.query(func.count(models.Armadilha.id)).filter(models.Armadilha.bairro_id == bairro_id).scalar() or 0


def serie_historica_bairro(db: Session, bairro_id: int) -> list[tuple[models.Ciclo, int, int]]:
    """[(ciclo, total de ovos, nº de armadilhas com coleta)] só dos ciclos em que o bairro
    teve coleta, em ordem cronológica."""
    linhas = (
        db.query(
            models.Ciclo,
            func.coalesce(func.sum(models.Coleta.contagem_ovos), 0),
            func.count(func.distinct(models.Armadilha.id)),
        )
        .join(models.Coleta, models.Coleta.ciclo_id == models.Ciclo.id)
        .join(models.Armadilha, models.Coleta.armadilha_id == models.Armadilha.id)
        .filter(models.Armadilha.bairro_id == bairro_id)
        .group_by(models.Ciclo.id)
        .order_by(models.Ciclo.numero)
        .all()
    )
    return [(ciclo, int(total), int(n)) for ciclo, total, n in linhas]


def listar_distritos(db: Session) -> list[models.Distrito]:
    return db.query(models.Distrito).all()


def listar_bairros(db: Session) -> list[models.Bairro]:
    return db.query(models.Bairro).all()


def listar_armadilhas(db: Session) -> list[models.Armadilha]:
    return db.query(models.Armadilha).order_by(models.Armadilha.codigo).all()


def listar_ciclos(db: Session) -> list[models.Ciclo]:
    return db.query(models.Ciclo).order_by(models.Ciclo.numero).all()


def ciclo_mais_recente(db: Session) -> models.Ciclo | None:
    return db.query(models.Ciclo).order_by(models.Ciclo.numero.desc()).first()


def ultimo_ciclo_com_coleta(db: Session, bairro_id: int) -> models.Ciclo | None:
    """O ciclo mais recente em que ESTE bairro teve alguma coleta (None se nunca teve)."""
    return (
        db.query(models.Ciclo)
        .join(models.Coleta, models.Coleta.ciclo_id == models.Ciclo.id)
        .join(models.Armadilha, models.Coleta.armadilha_id == models.Armadilha.id)
        .filter(models.Armadilha.bairro_id == bairro_id)
        .order_by(models.Ciclo.numero.desc())
        .first()
    )


def contagem_por_bairro_e_ciclo(db: Session, bairro_id: int, ciclo_id: int) -> int:
    """Soma a contagem de ovos de todas as armadilhas do bairro, naquele ciclo."""
    return (
        db.query(func.coalesce(func.sum(models.Coleta.contagem_ovos), 0))
        .join(models.Armadilha, models.Coleta.armadilha_id == models.Armadilha.id)
        .filter(models.Armadilha.bairro_id == bairro_id, models.Coleta.ciclo_id == ciclo_id)
        .scalar()
    )


def contagem_de_todos_bairros_no_ciclo(db: Session, ciclo_numero: int) -> dict[int, int]:
    """{bairro_id: contagem total} de um ciclo, numa consulta só (usado pelo mapa)."""
    linhas = (
        db.query(models.Armadilha.bairro_id, func.coalesce(func.sum(models.Coleta.contagem_ovos), 0))
        .join(models.Coleta, models.Coleta.armadilha_id == models.Armadilha.id)
        .join(models.Ciclo, models.Coleta.ciclo_id == models.Ciclo.id)
        .filter(models.Ciclo.numero == ciclo_numero)
        .group_by(models.Armadilha.bairro_id)
        .all()
    )
    return {bairro_id: int(total) for bairro_id, total in linhas}


def series_de_totais_por_bairro(db: Session) -> dict[int, list[tuple[int, "date", int]]]:
    """{bairro_id: [(nº do ciclo, início do ciclo, total de ovos)]} em ordem cronológica, numa
    consulta só. Só entram os ciclos em que o bairro teve coleta (ausência de coleta não é zero).
    É o material de treino do modelo de risco (ml/risco_rf.py)."""
    linhas = (
        db.query(
            models.Armadilha.bairro_id,
            models.Ciclo.numero,
            models.Ciclo.data_inicio,
            func.coalesce(func.sum(models.Coleta.contagem_ovos), 0),
        )
        .join(models.Coleta, models.Coleta.armadilha_id == models.Armadilha.id)
        .join(models.Ciclo, models.Coleta.ciclo_id == models.Ciclo.id)
        .group_by(models.Armadilha.bairro_id, models.Ciclo.id)
        .order_by(models.Armadilha.bairro_id, models.Ciclo.numero)
        .all()
    )
    series: dict[int, list] = {}
    for bairro_id, numero, inicio, total in linhas:
        series.setdefault(bairro_id, []).append((numero, inicio, int(total)))
    return series


def serie_historica_distrito(db: Session, distrito_id: int) -> list[tuple[int, "models.Ciclo", int]]:
    """Total de ovos por ciclo, somando todos os bairros de um distrito -- só entram
    ciclos em que o distrito teve alguma coleta (mesmo raciocínio de
    ciclos_anteriores_com_coleta: ausência de coleta não é contagem zero).

    Usado pela página de indicadores (tendência ao longo do tempo). Hoje só o
    Distrito Sanitário I tem série longa o suficiente pra virar um gráfico útil --
    os outros têm 1 ciclo só, e isso aparece naturalmente aqui (lista de 1 item),
    sem precisar de lógica especial: quando a GEVACZ mandar mais histórico de outro
    distrito, a série dele cresce sozinha."""
    linhas = (
        db.query(models.Ciclo, func.coalesce(func.sum(models.Coleta.contagem_ovos), 0))
        .join(models.Coleta, models.Coleta.ciclo_id == models.Ciclo.id)
        .join(models.Armadilha, models.Coleta.armadilha_id == models.Armadilha.id)
        .join(models.Bairro, models.Armadilha.bairro_id == models.Bairro.id)
        .filter(models.Bairro.distrito_id == distrito_id)
        .group_by(models.Ciclo.id)
        .order_by(models.Ciclo.numero)
        .all()
    )
    return [(ciclo.numero, ciclo.data_inicio, int(total)) for ciclo, total in linhas]


def ciclos_anteriores_com_coleta(
    db: Session, bairro_id: int, ciclo_atual: models.Ciclo, janela: int
) -> list[models.Ciclo]:
    """Ciclos anteriores ao atual em que ESTE bairro teve alguma coleta registrada.

    Um ciclo existir no banco não significa que todo bairro foi monitorado nele --
    com dado real, a cobertura varia por distrito/período (ex.: um distrito que só
    entrou no monitoramento num ciclo recente). Contar ciclos sem coleta pro bairro
    como "história com contagem zero" inflaria a média pra baixo e disparia falso
    alerta de risco alto -- por isso só entram ciclos com pelo menos uma linha de
    Coleta pra alguma armadilha deste bairro."""
    return (
        db.query(models.Ciclo)
        .join(models.Coleta, models.Coleta.ciclo_id == models.Ciclo.id)
        .join(models.Armadilha, models.Coleta.armadilha_id == models.Armadilha.id)
        .filter(models.Armadilha.bairro_id == bairro_id, models.Ciclo.numero < ciclo_atual.numero)
        .distinct()
        .order_by(models.Ciclo.numero.desc())
        .limit(janela)
        .all()
    )
