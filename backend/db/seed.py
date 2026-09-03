"""Gera dados sintéticos pra demonstrar o pipeline coleta -> previsao -> alerta
ANTES de existir dado real (a Secretaria/GEVACZ ainda não passou o histórico).

Roda com: python -m db.seed

Troque isto pelo carregamento do dado real assim que ele chegar -- o resto do
código (previsao/service.py, dashboard/router.py) não muda nada, porque só
depende das tabelas coleta/models.py, não de como elas foram populadas.
"""
import random
from datetime import date, timedelta

from coleta import models as coleta_models
from shared.database import Base, SessionLocal, engine

random.seed(42)

# Nomes de distrito são PLACEHOLDER -- substituir pelos Distritos Sanitários reais
# do Recife (GEVACZ) antes da entrega.
DISTRITOS_E_BAIRROS = {
    "Distrito Sanitário I (placeholder)": ["Bairro A1", "Bairro A2", "Bairro A3"],
    "Distrito Sanitário II (placeholder)": ["Bairro B1", "Bairro B2", "Bairro B3"],
    "Distrito Sanitário III (placeholder)": ["Bairro C1", "Bairro C2", "Bairro C3"],
}
ARMADILHAS_POR_BAIRRO = 3
CICLOS_HISTORICOS = 6  # + 1 ciclo atual = 7 no total


def seed():
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        if db.query(coleta_models.Distrito).first():
            print("Já existe dado -- rode com um banco novo (apague ovitrampas.db) se quiser regerar.")
            return

        bairros = []
        for nome_distrito, nomes_bairros in DISTRITOS_E_BAIRROS.items():
            distrito = coleta_models.Distrito(nome=nome_distrito)
            db.add(distrito)
            db.flush()
            for nome_bairro in nomes_bairros:
                bairro = coleta_models.Bairro(nome=nome_bairro, distrito_id=distrito.id)
                db.add(bairro)
                db.flush()
                bairros.append(bairro)
                for i in range(ARMADILHAS_POR_BAIRRO):
                    db.add(coleta_models.Armadilha(codigo=f"{nome_bairro}-ARM{i+1}", bairro_id=bairro.id))
        db.flush()

        hoje = date.today()
        ciclos = []
        for numero in range(1, CICLOS_HISTORICOS + 2):
            inicio = hoje - timedelta(days=15 * (CICLOS_HISTORICOS + 1 - numero))
            ciclo = coleta_models.Ciclo(numero=numero, data_inicio=inicio, data_fim=inicio + timedelta(days=14))
            db.add(ciclo)
            db.flush()
            ciclos.append(ciclo)

        armadilhas = db.query(coleta_models.Armadilha).all()
        ciclo_atual = ciclos[-1]

        # dois bairros recebem um "surto" simulado no ciclo atual, pra já dar pra
        # ver o alerta de risco alto disparando sem esperar dado real.
        bairros_em_surto = {bairros[0].id, bairros[4].id}

        for armadilha in armadilhas:
            for ciclo in ciclos:
                base = random.randint(0, 15)
                if ciclo.id == ciclo_atual.id and armadilha.bairro_id in bairros_em_surto:
                    contagem = base + random.randint(40, 80)  # pico acima da média histórica
                else:
                    contagem = base
                db.add(
                    coleta_models.Coleta(
                        armadilha_id=armadilha.id,
                        ciclo_id=ciclo.id,
                        contagem_ovos=contagem,
                    )
                )
        db.commit()
        print(f"Seed ok: {len(bairros)} bairros, {len(armadilhas)} armadilhas, {len(ciclos)} ciclos.")
        print(f"Bairros com pico simulado no ciclo atual (devem virar alerta): {[b.nome for b in bairros if b.id in bairros_em_surto]}")
    finally:
        db.close()


if __name__ == "__main__":
    seed()
