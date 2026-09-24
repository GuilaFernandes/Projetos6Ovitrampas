from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from coleta.router import router as coleta_router
from dashboard.router import router as dashboard_router
from previsao.router import router as previsao_router
from previsao.scheduler import iniciar_agendador
from shared.database import Base, engine

Base.metadata.create_all(bind=engine)


@asynccontextmanager
async def lifespan(app: FastAPI):
    agendador = iniciar_agendador()
    yield
    agendador.shutdown()


app = FastAPI(title="Plataforma de Monitoramento de Ovitrampas -- MVP", lifespan=lifespan)


@app.middleware("http")
async def sem_cache_heuristico(request, call_next):
    # Sem Cache-Control, o navegador aplica cache heurístico e pode servir uma
    # versão velha do frontend/index.html (ou de outro estático) sem bater no
    # servidor, mesmo depois de um `git pull` com mudança real. `no-cache`
    # mantém a revalidação via ETag (não força redownload completo a cada
    # request), só impede o navegador de assumir "ainda válido" sem perguntar.
    resposta = await call_next(request)
    resposta.headers["Cache-Control"] = "no-cache"
    return resposta


app.include_router(coleta_router)
app.include_router(previsao_router)
app.include_router(dashboard_router)


@app.get("/api")
def raiz():
    return {
        "status": "ok",
        "modulos_ativos": ["coleta", "previsao", "dashboard"],
        "leitura": "fora do escopo principal nesta fase (extra) -- ver leitura/README.md",
    }


# Frontend estático único (sem build/dev server separado -- decisão da skill do
# projeto, prazo de 1 mês). Montado por último pra não sombrear as rotas de API acima.
FRONTEND_DIR = Path(__file__).parent / "frontend"
app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
