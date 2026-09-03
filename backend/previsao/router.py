from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from previsao import schemas, service
from shared.database import get_db

router = APIRouter(prefix="/previsao", tags=["previsao"])


@router.post("/recalcular")
def recalcular(db: Session = Depends(get_db)):
    """Dispara na hora o mesmo cálculo do job semanal -- útil pra demo/pitch,
    já que esperar uma semana de verdade não é viável em ensaio."""
    resultados = service.recalcular_todos_os_bairros(db)
    return {"bairros_recalculados": len(resultados)}


@router.get("/risco", response_model=list[schemas.RiscoBairroOut])
def risco_atual(db: Session = Depends(get_db)):
    return service.listar_risco_mais_recente(db)


@router.get("/alertas", response_model=list[schemas.AlertaOut])
def alertas(status: str | None = None, db: Session = Depends(get_db)):
    return service.listar_alertas(db, status=status)


@router.post("/alertas/{alerta_id}/status")
def atualizar_status_alerta(alerta_id: int, novo_status: str, db: Session = Depends(get_db)):
    alerta = service.marcar_status_alerta(db, alerta_id, novo_status)
    if alerta is None:
        raise HTTPException(status_code=404, detail="alerta não encontrado")
    return {"id": alerta.id, "status": alerta.status}
