"""Job semanal do modelo preditivo -- roda dentro do próprio processo do backend
(BackgroundScheduler in-process), sem fila de mensagens nem worker separado,
seguindo a mesma decisão arquitetural do resto do MVP (monólito, IA síncrona).
"""
from apscheduler.schedulers.background import BackgroundScheduler

from previsao.service import recalcular_todos_os_bairros
from shared.database import SessionLocal

_scheduler = BackgroundScheduler(timezone="America/Recife")


def _job_semanal():
    db = SessionLocal()
    try:
        recalcular_todos_os_bairros(db)
    finally:
        db.close()


def iniciar_agendador() -> BackgroundScheduler:
    if not _scheduler.running:
        # toda segunda-feira às 06h -- ajustar o dia/hora com o grupo se fizer mais
        # sentido alinhar com outro momento do fluxo de coleta.
        _scheduler.add_job(_job_semanal, "cron", day_of_week="mon", hour=6, id="previsao_semanal", replace_existing=True)
        _scheduler.start()
    return _scheduler
