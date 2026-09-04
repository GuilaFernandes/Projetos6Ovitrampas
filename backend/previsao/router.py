"""Ações do módulo de previsão. As leituras (risco e alertas) são expostas pelo
`dashboard/`, que é quem agrega dado pra tela -- não duplicamos aqui."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from previsao import service
from previsao.models import StatusAlerta
from shared.database import get_db

router = APIRouter(prefix="/previsao", tags=["previsao"])


@router.post("/recalcular")
def recalcular(db: Session = Depends(get_db)):
    """Dispara na hora o mesmo cálculo do job semanal -- útil pra demo/pitch,
    já que esperar uma semana de verdade não é viável em ensaio."""
    resultados = service.recalcular_todos_os_bairros(db)
    return {"bairros_recalculados": len(resultados)}


@router.post("/alertas/{alerta_id}/status")
def atualizar_status_alerta(alerta_id: int, novo_status: StatusAlerta, db: Session = Depends(get_db)):
    alerta = service.marcar_status_alerta(db, alerta_id, novo_status)
    if alerta is None:
        raise HTTPException(status_code=404, detail="alerta não encontrado")
    return {"id": alerta.id, "status": alerta.status}
