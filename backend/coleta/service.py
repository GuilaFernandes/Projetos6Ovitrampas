"""Único ponto de escrita/leitura nas tabelas de coleta. `previsao` e `dashboard`
chamam estas funções -- nunca fazem query direto nos models de coleta."""
from sqlalchemy import func
from sqlalchemy.orm import Session

from coleta import models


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
