"""Ações do módulo de previsão. As leituras (risco e alertas) são expostas pelo
`dashboard/`, que é quem agrega dado pra tela -- não duplicamos aqui."""
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from previsao import service
from previsao.models import StatusAlerta
from seguranca import service as seguranca_service
from seguranca.deps import exige, ip_do_cliente, pode_no_distrito
from seguranca.models import Usuario
from seguranca.permissoes import GERIR_ALERTAS, RECALCULAR
from shared.database import get_db

router = APIRouter(prefix="/previsao", tags=["previsao"])


@router.post("/recalcular")
def recalcular(request: Request, usuario: Usuario = Depends(exige(RECALCULAR)), db: Session = Depends(get_db)):
    """Dispara na hora o mesmo cálculo do job semanal -- útil pra demo/pitch,
    já que esperar uma semana de verdade não é viável em ensaio."""
    resultados = service.recalcular_todos_os_bairros(db)
    seguranca_service.registrar_auditoria(
        db, "risco_recalculado", usuario=usuario, ip=ip_do_cliente(request), detalhe={"bairros": len(resultados)}
    )
    return {"bairros_recalculados": len(resultados)}


@router.post("/alertas/{alerta_id}/status")
def atualizar_status_alerta(
    alerta_id: int,
    novo_status: StatusAlerta,
    request: Request,
    usuario: Usuario = Depends(exige(GERIR_ALERTAS)),
    db: Session = Depends(get_db),
):
    existente = service.obter_alerta(db, alerta_id)
    if existente is None:
        raise HTTPException(status_code=404, detail="alerta não encontrado")
    ip = ip_do_cliente(request)
    if not pode_no_distrito(usuario, existente.distrito_id):
        # supervisor de outro distrito: nega e deixa rastro
        seguranca_service.registrar_auditoria(
            db, "acesso_negado", usuario=usuario, ip=ip, sucesso=False, entidade="alerta", entidade_id=alerta_id,
            detalhe={"motivo": "alerta de outro distrito"},
        )
        raise HTTPException(status_code=403, detail="Este alerta pertence a outro distrito.")

    anterior = existente.status
    alerta = service.marcar_status_alerta(db, alerta_id, novo_status)
    seguranca_service.registrar_auditoria(
        db, "alerta_status", usuario=usuario, ip=ip, entidade="alerta", entidade_id=alerta_id,
        detalhe={"de": anterior, "para": novo_status.value},
    )
    return {"id": alerta.id, "status": alerta.status}
