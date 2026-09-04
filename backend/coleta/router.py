from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from coleta import schemas, service
from shared.database import get_db

router = APIRouter(prefix="/coleta", tags=["coleta"])


@router.post("/registros", response_model=schemas.ColetaOut)
def registrar(payload: schemas.ColetaCreate, db: Session = Depends(get_db)):
    try:
        return service.registrar_coleta(db, payload.armadilha_codigo, payload.ciclo_numero, payload.contagem_ovos)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/distritos", response_model=list[schemas.DistritoOut])
def distritos(db: Session = Depends(get_db)):
    return service.listar_distritos(db)


@router.get("/bairros", response_model=list[schemas.BairroOut])
def bairros(db: Session = Depends(get_db)):
    return service.listar_bairros(db)


@router.get("/armadilhas", response_model=list[schemas.ArmadilhaOut])
def armadilhas(db: Session = Depends(get_db)):
    return service.listar_armadilhas(db)


@router.get("/ciclos", response_model=list[schemas.CicloOut])
def ciclos(db: Session = Depends(get_db)):
    return service.listar_ciclos(db)
