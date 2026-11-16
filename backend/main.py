import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from coleta.router import router as coleta_router
from dashboard.router import router as dashboard_router
from previsao.router import router as previsao_router
from previsao.scheduler import iniciar_agendador
from seguranca import config as seguranca_config
from seguranca import models as _modelos_seguranca  # noqa: F401  (registra usuarios/sessoes/auditoria no create_all)
from seguranca.middleware import cabecalhos_de_seguranca, limitar_tamanho_do_corpo
from seguranca.models import Usuario
from seguranca.rotacionar_chaves import cifrar_legado
from seguranca.router import router as seguranca_router
from shared.ajustes_schema import aplicar_ajustes_de_schema
from shared.database import Base, SessionLocal, engine

# Cria só o que FALTA: as tabelas de sempre (dados reais incluídos) ficam intactas; as de
# segurança (usuarios, sessoes, auditoria) são acrescentadas ao mesmo banco.
Base.metadata.create_all(bind=engine)
aplicar_ajustes_de_schema(engine)
cifrar_legado(engine)  # dado pessoal que estava em claro passa a ser cifrado (idempotente)

log = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(app: FastAPI):
    db = SessionLocal()
    try:
        if db.query(Usuario).count() == 0:
            log.warning(
                "Nenhum usuário cadastrado: ninguém consegue entrar. Crie o primeiro administrador com:  "
                "python -m seguranca.criar_usuario --username SEU_USUARIO --nome \"Seu Nome\" --papel admin"
            )
    finally:
        db.close()
    agendador = iniciar_agendador()
    yield
    agendador.shutdown()


# Swagger/OpenAPI mostram o mapa inteiro da API: só com OVITRAMPAS_DOCS=1 (desenvolvimento).
_docs = seguranca_config.DOCS_ATIVAS
app = FastAPI(
    title="Plataforma de Monitoramento de Ovitrampas -- MVP",
    lifespan=lifespan,
    docs_url="/docs" if _docs else None,
    redoc_url="/redoc" if _docs else None,
    openapi_url="/openapi.json" if _docs else None,
)

# Ordem importa: o último registrado é o mais externo. Os cabeçalhos de segurança ficam por
# fora pra valerem também pra respostas geradas pelo limitador de tamanho (413).
app.middleware("http")(limitar_tamanho_do_corpo)
app.middleware("http")(cabecalhos_de_seguranca)

app.include_router(seguranca_router)
app.include_router(coleta_router)
app.include_router(previsao_router)
app.include_router(dashboard_router)


@app.get("/api")
def raiz():
    """Verificação de saúde (pública de propósito: não revela módulos nem versões)."""
    return {"status": "ok"}


# Frontend estático único (sem build/dev server separado -- decisão da skill do
# projeto, prazo de 1 mês). Montado por último pra não sombrear as rotas de API acima.
# Os arquivos estáticos são públicos (HTML/JS/CSS/GeoJSON sem nenhum dado de ninguém);
# todo DADO só sai pelas rotas acima, que exigem login.
FRONTEND_DIR = Path(__file__).parent / "frontend"
app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
