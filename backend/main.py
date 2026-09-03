from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from coleta.router import router as coleta_router
from dashboard.router import router as dashboard_router
from previsao.router import router as previsao_router
from previsao.scheduler import iniciar_agendador
from shared.database import Base, engine

Base.metadata.create_all(bind=engine)

app = FastAPI(title="Plataforma de Monitoramento de Ovitrampas -- MVP")

app.include_router(coleta_router)
app.include_router(previsao_router)
app.include_router(dashboard_router)


@app.on_event("startup")
def _startup():
    iniciar_agendador()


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
