import hashlib
import os
from datetime import date

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from sqlalchemy.orm import Session

from coleta import importacao, schemas, service
from seguranca import config
from seguranca import service as seguranca_service
from seguranca.deps import exige, get_db_dados, ip_do_cliente
from seguranca.models import Usuario
from seguranca.permissoes import CRIAR_CICLO, IMPORTAR, LER, REGISTRAR_COLETA

router = APIRouter(prefix="/coleta", tags=["coleta"])

_ler = exige(LER)


def _limitar_escrita_pesada(usuario: Usuario) -> None:
    if not seguranca_service.limitador_escrita_pesada.permitir(f"escrita:{usuario.id}"):
        raise HTTPException(status_code=429, detail="Muitas operações seguidas. Aguarde um minuto.")


def _reavaliar_risco(db: Session) -> None:
    """Dado novo gravado => risco e alertas refletem já, sem esperar o job semanal.
    Se falhar, a coleta já está salva; o job semanal ou o botão de recalcular refazem."""
    from previsao.service import recalcular_todos_os_bairros

    try:
        recalcular_todos_os_bairros(db)
    except Exception:  # noqa: BLE001
        db.rollback()


@router.post("/registros", response_model=schemas.ColetaOut)
def registrar(
    payload: schemas.ColetaCreate,
    request: Request,
    usuario: Usuario = Depends(exige(REGISTRAR_COLETA)),
    db: Session = Depends(get_db_dados),
):
    try:
        coleta = service.registrar_coleta(db, payload.armadilha_codigo, payload.ciclo_numero, payload.contagem_ovos)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    _reavaliar_risco(db)
    seguranca_service.registrar_auditoria(
        db, "coleta_registrada", usuario=usuario, ip=ip_do_cliente(request), entidade="coleta", entidade_id=coleta.id,
        detalhe={"armadilha": payload.armadilha_codigo, "ciclo": payload.ciclo_numero, "contagem": payload.contagem_ovos},
    )
    return coleta


@router.post("/ciclos", response_model=schemas.CicloOut, status_code=201)
def criar_ciclo(
    dados: schemas.CicloCreate,
    request: Request,
    usuario: Usuario = Depends(exige(CRIAR_CICLO)),
    db: Session = Depends(get_db_dados),
):
    """Abre um ciclo novo (uma nova análise). Depois dele dá pra lançar coletas à mão ou importar planilha."""
    _limitar_escrita_pesada(usuario)
    try:
        ciclo = service.criar_ciclo(db, dados.data_inicio, dados.data_fim, dados.numero)
    except service.ErroColeta as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc))
    seguranca_service.registrar_auditoria(
        db, "ciclo_criado", usuario=usuario, ip=ip_do_cliente(request), entidade="ciclo", entidade_id=ciclo.numero,
        detalhe={"inicio": ciclo.data_inicio.isoformat(), "fim": ciclo.data_fim.isoformat()},
    )
    return ciclo


@router.post("/importar")
def importar(
    request: Request,
    arquivo: UploadFile = File(...),
    data_inicio: date | None = Form(default=None),
    data_fim: date | None = Form(default=None),
    simular: bool = Form(default=True),
    usuario: Usuario = Depends(exige(IMPORTAR)),
    db: Session = Depends(get_db_dados),
):
    """Importa uma planilha (.csv/.xlsx) de nova análise. `simular=true` (o padrão, de propósito)
    só mostra o que aconteceria; `simular=false` grava, e só se NÃO houver nenhum erro."""
    _limitar_escrita_pesada(usuario)
    if (data_inicio is None) != (data_fim is None):
        raise HTTPException(status_code=422, detail="Informe as duas datas do ciclo (início e fim) ou nenhuma.")

    conteudo = arquivo.file.read(config.UPLOAD_MAX_BYTES + 1)
    if len(conteudo) > config.UPLOAD_MAX_BYTES:
        raise HTTPException(status_code=413, detail=f"Arquivo maior que {config.UPLOAD_MAX_BYTES // (1024 * 1024)} MB.")
    # o nome vem do cliente: só serve pra decidir o formato e aparecer (sanitizado) na auditoria
    nome = os.path.basename(arquivo.filename or "")[:100]

    try:
        janela = (data_inicio, data_fim) if data_inicio else None
        resultado = importacao.importar(db, nome, conteudo, janela_padrao=janela, simular=simular)
    except service.ErroColeta as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc))

    if resultado["aplicado"]:
        _reavaliar_risco(db)
    seguranca_service.registrar_auditoria(
        db,
        "importacao_aplicada" if resultado["aplicado"] else "importacao_simulada",
        usuario=usuario,
        ip=ip_do_cliente(request),
        entidade="importacao",
        sucesso=resultado["total_erros"] == 0,
        detalhe={
            "arquivo": nome,
            "sha256": hashlib.sha256(conteudo).hexdigest(),
            "linhas": resultado["linhas_lidas"],
            "coletas": resultado["coletas_a_gravar"],
            "ciclos": [c["numero"] for c in resultado["ciclos"]],
            "erros": resultado["total_erros"],
        },
    )
    return resultado


@router.get("/distritos", response_model=list[schemas.DistritoOut], dependencies=[Depends(_ler)])
def distritos(db: Session = Depends(get_db_dados)):
    return service.listar_distritos(db)


@router.get("/bairros", response_model=list[schemas.BairroOut], dependencies=[Depends(_ler)])
def bairros(db: Session = Depends(get_db_dados)):
    return service.listar_bairros(db)


@router.get("/armadilhas", response_model=list[schemas.ArmadilhaOut], dependencies=[Depends(_ler)])
def armadilhas(db: Session = Depends(get_db_dados)):
    return service.listar_armadilhas(db)


@router.get("/ciclos", response_model=list[schemas.CicloOut], dependencies=[Depends(_ler)])
def ciclos(db: Session = Depends(get_db_dados)):
    return service.listar_ciclos(db)

