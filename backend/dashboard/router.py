"""Endpoints que o dashboard web consome. Só lê -- nunca grava -- e só chama as
funções públicas de coleta/service.py e previsao/service.py, nunca os models
direto de outro módulo."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from coleta import service as coleta_service
from previsao import schemas as previsao_schemas
from previsao import service as previsao_service
from shared.database import get_db

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("/risco-por-bairro", response_model=list[previsao_schemas.RiscoBairroOut])
def risco_por_bairro(db: Session = Depends(get_db)):
    return previsao_service.listar_risco_mais_recente(db)


@router.get("/contagem-por-bairro")
def contagem_por_bairro(ciclo_numero: int, db: Session = Depends(get_db)):
    """Contagem total por bairro num ciclo -- alimenta o mapa (bairro/ciclo)."""
    contagens = coleta_service.contagem_de_todos_bairros_no_ciclo(db, ciclo_numero)
    return [{"bairro_id": b, "contagem": c} for b, c in contagens.items()]


@router.get("/central-de-alertas", response_model=list[previsao_schemas.AlertaOut])
def central_de_alertas(distrito_id: int | None = None, db: Session = Depends(get_db)):
    """Tela que o supervisor de distrito confere: alertas não resolvidos, mais
    recentes primeiro. Este endpoint É o "canal de alerta" do MVP -- sem
    WhatsApp/e-mail nesta fase (ver README)."""
    return previsao_service.listar_alertas(db, distrito_id=distrito_id)
