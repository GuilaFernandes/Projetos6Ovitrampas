"""Endpoints que o dashboard web consome. Só lê -- nunca grava -- e só chama as
funções públicas de coleta/service.py e previsao/service.py, nunca os models
direto de outro módulo. Toda rota exige login (permissão `ler`)."""
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from coleta import service as coleta_service
from dashboard import relatorio
from ml import risco_rf
from seguranca import estego
from seguranca import service as seguranca_service
from previsao import schemas as previsao_schemas
from previsao import service as previsao_service
from seguranca.deps import exige, get_db_dados, ip_do_cliente
from seguranca.models import Usuario
from seguranca.permissoes import LER
from shared.config import JANELA_HISTORICO_CICLOS, LIMIAR_RISCO_ALTO, LIMIAR_RISCO_MEDIO, MIN_CICLOS_HISTORICO

# Mesmo objeto nas duas pontas: o FastAPI resolve a dependência uma vez só por requisição.
_ler = exige(LER)
router = APIRouter(prefix="/dashboard", tags=["dashboard"], dependencies=[Depends(_ler)])


@router.get("/risco-por-bairro", response_model=list[previsao_schemas.RiscoBairroOut])
def risco_por_bairro(db: Session = Depends(get_db_dados)):
    return previsao_service.listar_risco_mais_recente(db)


@router.get("/contagem-por-bairro")
def contagem_por_bairro(ciclo_numero: int, db: Session = Depends(get_db_dados)):
    """Contagem total por bairro num ciclo -- alimenta o mapa (bairro/ciclo)."""
    contagens = coleta_service.contagem_de_todos_bairros_no_ciclo(db, ciclo_numero)
    return [{"bairro_id": b, "contagem": c} for b, c in contagens.items()]


@router.get("/central-de-alertas", response_model=list[previsao_schemas.AlertaOut])
def central_de_alertas(
    distrito_id: int | None = None,
    incluir_resolvidos: bool = False,
    usuario: Usuario = Depends(_ler),
    db: Session = Depends(get_db_dados),
):
    """Tela que o supervisor de distrito confere: alertas não resolvidos, mais
    recentes primeiro. Este endpoint É o "canal de alerta" do MVP -- sem
    WhatsApp/e-mail nesta fase (ver README).

    Supervisor restrito a um distrito só recebe os alertas dele (filtro aplicado no
    servidor -- não adianta mexer no parâmetro).

    `incluir_resolvidos=true` é usado pela página de Indicadores, que precisa do
    histórico completo (inclusive resolvidos) pra calcular a taxa de resolução --
    a tela de alertas continua usando o default (só os em aberto)."""
    if usuario.distrito_id is not None:
        distrito_id = usuario.distrito_id
    return previsao_service.listar_alertas(db, distrito_id=distrito_id, incluir_resolvidos=incluir_resolvidos)


@router.get("/serie-historica")
def serie_historica(distrito_id: int, db: Session = Depends(get_db_dados)):
    """Total de ovos por ciclo num distrito -- alimenta o gráfico de tendência da
    página de Indicadores. Ver aviso em coleta.service.serie_historica_distrito
    sobre cobertura parcial (hoje só o Distrito I tem série longa)."""
    linhas = coleta_service.serie_historica_distrito(db, distrito_id)
    return [
        {"ciclo_numero": numero, "data_inicio": data_inicio.isoformat(), "total": total}
        for numero, data_inicio, total in linhas
    ]


@router.get("/exportar-relatorio.png")
def exportar_relatorio(request: Request, usuario: Usuario = Depends(_ler), db: Session = Depends(get_db_dados)):
    """Relatório de risco em PNG com **marca d'água esteganográfica**: quem exportou, quando e de qual base ficam
    escondidos nos pixels (e a exportação vai pra auditoria). Vazou? O admin descobre a origem em Admin."""
    if not seguranca_service.limitador_escrita_pesada.permitir(f"export:{usuario.id}"):
        raise HTTPException(status_code=429, detail="Muitas exportações seguidas. Aguarde um minuto.")
    nomes = {b.id: b.nome for b in coleta_service.listar_bairros(db)}
    riscos = [r for r in previsao_service.listar_risco_mais_recente(db) if r.nivel_risco != "indisponivel"]
    riscos.sort(key=lambda r: (r.prob_alto or 0), reverse=True)
    linhas = [
        {"nome": nomes.get(r.bairro_id, str(r.bairro_id)), "nivel": getattr(r.nivel_risco, "value", r.nivel_risco),
         "prob_alto": r.prob_alto, "contagem_atual": r.contagem_atual}
        for r in riscos[:20]
    ]
    base = getattr(request.state, "base_ativa", "real")
    dados = estego.criar_dados(usuario.id, usuario.username, base)
    png = estego.embutir(relatorio.desenhar(linhas, base), dados)
    seguranca_service.registrar_auditoria(
        db, "relatorio_exportado", usuario=usuario, ip=ip_do_cliente(request), entidade="relatorio",
        entidade_id=dados["id"], detalhe={"base": base, "linhas": len(linhas), "marca": dados["id"]},
    )
    return Response(png, media_type="image/png", headers={"Content-Disposition": 'attachment; filename="risco-por-bairro.png"'})


@router.get("/modelo-risco")
def modelo_risco(request: Request, db: Session = Depends(get_db_dados)):
    """Como o modelo de risco (Random Forest) foi montado e QUÃO BEM ele se sai: dados usados,
    importância das variáveis e a validação temporal. Só leitura, só dado agregado."""
    sintetica = getattr(request.state, "base_ativa", "real") == "sintetica"
    return risco_rf.descrever(coleta_service.series_de_totais_por_bairro(db), sintetica=sintetica)


@router.get("/historico-bairro")
def historico_bairro(bairro_id: int, db: Session = Depends(get_db_dados)):
    """Histórico completo de UM bairro: total de ovos por ciclo, média por armadilha e o
    risco que o modelo teria dado em cada ciclo (média histórica, razão, nível)."""
    bairro = coleta_service.obter_bairro(db, bairro_id)
    if bairro is None:
        raise HTTPException(status_code=404, detail="Bairro não encontrado.")

    linhas = coleta_service.serie_historica_bairro(db, bairro_id)  # [(ciclo, total, n_armadilhas)]
    riscos = previsao_service.historico_risco([total for _, total, _ in linhas])

    serie = []
    for (ciclo, total, n_arm), risco in zip(linhas, riscos):
        serie.append(
            {
                "ciclo_numero": ciclo.numero,
                "data_inicio": ciclo.data_inicio.isoformat(),
                "data_fim": ciclo.data_fim.isoformat(),
                "total": total,
                "armadilhas_coletadas": n_arm,
                "media_por_armadilha": round(total / n_arm, 2) if n_arm else None,
                **risco,
            }
        )

    resumo = None
    if serie:
        pico = max(serie, key=lambda s: s["total"])
        ultimo = serie[-1]
        anterior = serie[-2] if len(serie) > 1 else None
        variacao = None
        if anterior and anterior["total"] > 0:
            variacao = round((ultimo["total"] - anterior["total"]) / anterior["total"] * 100, 1)
        resumo = {
            "ciclos_com_dado": len(serie),
            "total_acumulado": sum(s["total"] for s in serie),
            "media_por_ciclo": round(sum(s["total"] for s in serie) / len(serie), 1),
            "pico": {"ciclo_numero": pico["ciclo_numero"], "data_inicio": pico["data_inicio"], "total": pico["total"]},
            "ultimo": {k: ultimo[k] for k in ("ciclo_numero", "data_inicio", "total", "media_historica", "razao", "nivel_risco")},
            "variacao_vs_anterior_pct": variacao,
            "ciclos_em_risco_alto": sum(1 for s in serie if s["nivel_risco"] == "alto"),
        }

    return {
        "bairro": {
            "id": bairro.id,
            "nome": bairro.nome,
            "distrito_id": bairro.distrito_id,
            "armadilhas_cadastradas": coleta_service.contar_armadilhas_do_bairro(db, bairro_id),
        },
        # os limiares da regra de risco vêm daqui pro gráfico não duplicar (e divergir de) shared/config.py
        "parametros": {
            "medio": LIMIAR_RISCO_MEDIO,
            "alto": LIMIAR_RISCO_ALTO,
            "janela_ciclos": JANELA_HISTORICO_CICLOS,
            "min_ciclos": MIN_CICLOS_HISTORICO,
        },
        "resumo": resumo,
        "serie": serie,
    }

