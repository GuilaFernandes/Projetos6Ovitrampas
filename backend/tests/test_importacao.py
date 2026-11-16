"""Novas análises: criar ciclo e importar planilha (CSV/XLSX), com simulação, validação
linha a linha, tudo-ou-nada e as defesas contra arquivo malicioso."""
import io
import zipfile
from datetime import date, datetime

import pytest

from coleta import models as coleta_models
from previsao import models as previsao_models
from seguranca import config
from seguranca.models import Auditoria
from tests.conftest import criar_bairro, criar_ciclo, registrar_contagem
from tests.helpers import ModeloFalso, entrar_como

CAB = "ID,Data início ciclo,Data fim ciclo,Quantidade manual,Distrito,Bairro\n"


def csv_bytes(*linhas, cab=CAB):
    return (cab + "\n".join(linhas) + "\n").encode("utf-8")


def xlsx_bytes(linhas):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    for linha in linhas:
        ws.append(linha)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def enviar(cliente, headers, conteudo, nome="analise.csv", simular=True, **form):
    dados = {"simular": "true" if simular else "false", **{k: str(v) for k, v in form.items()}}
    return cliente.post("/coleta/importar", headers=headers, data=dados, files={"arquivo": (nome, conteudo)})


@pytest.fixture()
def base(sessao_db):
    """Um distrito/bairro com histórico de 3 ciclos (01/01 a 14/02/2026, em janelas de 15 dias) e 1 armadilha."""
    bairro, armadilha = criar_bairro(sessao_db, "CENTRO")
    for n, v in ((1, 10), (2, 10), (3, 10)):
        registrar_contagem(sessao_db, armadilha, criar_ciclo(sessao_db, n), v)
    sessao_db.commit()
    return bairro, armadilha


def contar(db, modelo):
    return db.query(modelo).count()


# ======================================================================== criar ciclo
def test_criar_ciclo_usa_o_proximo_numero_por_padrao(cliente, sessao_db, base):
    _, h = entrar_como(cliente, sessao_db, "analista")
    r = cliente.post("/coleta/ciclos", headers=h, json={"data_inicio": "2026-03-01", "data_fim": "2026-03-15"})
    assert r.status_code == 201 and r.json()["numero"] == 4
    assert sessao_db.query(Auditoria).filter_by(acao="ciclo_criado").count() == 1


@pytest.mark.parametrize(
    "corpo, status",
    [
        ({"data_inicio": "2026-03-15", "data_fim": "2026-03-01"}, 422),  # fim antes do início
        ({"data_inicio": "2026-03-01", "data_fim": "2026-09-01"}, 422),  # dura demais
        ({"data_inicio": "1999-01-01", "data_fim": "1999-01-10"}, 422),  # ano absurdo
        ({"data_inicio": "2025-01-01", "data_fim": "2025-01-15"}, 422),  # antes do mais recente (ordem)
        ({"data_inicio": "2026-03-01", "data_fim": "2026-03-15", "numero": 2}, 409),  # número já usado
        ({"data_inicio": "2026-03-01", "data_fim": "2026-03-15", "numero": 3}, 409),
        ({"data_inicio": "2026-03-01", "data_fim": "2026-03-15", "numero": 0}, 422),
        ({"data_inicio": "2026-03-01", "data_fim": "2026-03-15", "extra": 1}, 422),
        ({"data_inicio": "ontem", "data_fim": "2026-03-15"}, 422),
    ],
)
def test_criar_ciclo_valida_as_regras(cliente, sessao_db, base, corpo, status):
    _, h = entrar_como(cliente, sessao_db, "analista")
    assert cliente.post("/coleta/ciclos", headers=h, json=corpo).status_code == status
    assert contar(sessao_db, coleta_models.Ciclo) == 3  # nada foi criado


def test_criar_ciclo_com_as_mesmas_datas_de_um_existente_da_409(cliente, sessao_db, base):
    _, h = entrar_como(cliente, sessao_db, "analista")
    r = cliente.post("/coleta/ciclos", headers=h, json={"data_inicio": "2026-01-31", "data_fim": "2026-02-14"})
    assert r.status_code == 409


# ======================================================================== simulação
def test_simular_mostra_o_plano_e_nao_grava_nada(cliente, sessao_db, base):
    _, h = entrar_como(cliente, sessao_db, "analista")
    csv = csv_bytes("CENTRO-ARM1,15/03/2026,28/03/2026,25,1,CENTRO", "NOVA-01,15/03/2026,28/03/2026,7,1,CENTRO")
    r = enviar(cliente, h, csv)
    assert r.status_code == 200
    corpo = r.json()
    assert corpo["aplicado"] is False and corpo["simulacao"] is True and corpo["total_erros"] == 0
    assert corpo["ciclos"] == [
        {"data_inicio": "2026-03-15", "data_fim": "2026-03-28", "numero": 4, "novo": True, "coletas_novas": 2, "coletas_atualizadas": 0}
    ]
    assert [a["codigo"] for a in corpo["armadilhas_novas"]] == ["NOVA-01"]
    assert contar(sessao_db, coleta_models.Ciclo) == 3 and contar(sessao_db, coleta_models.Coleta) == 3


def test_simular_e_o_padrao_quando_o_campo_nao_e_enviado(cliente, sessao_db, base):
    _, h = entrar_como(cliente, sessao_db, "analista")
    csv = csv_bytes("CENTRO-ARM1,15/03/2026,28/03/2026,25,1,CENTRO")
    r = cliente.post("/coleta/importar", headers=h, files={"arquivo": ("a.csv", csv)})  # sem `simular`
    assert r.json()["aplicado"] is False and contar(sessao_db, coleta_models.Coleta) == 3


# ======================================================================== aplicação
def test_importar_cria_ciclo_novo_armadilhas_bairros_e_distritos(cliente, sessao_db, base):
    _, h = entrar_como(cliente, sessao_db, "analista")
    csv = csv_bytes(
        "CENTRO-ARM1,15/03/2026,28/03/2026,25,1,CENTRO",
        "ABC-01,15/03/2026,28/03/2026,7,2,Bairro Novo",  # bairro e distrito novos
        "ABC-02,15/03/2026,28/03/2026,9,2,BAIRRO NOVO",
    )
    r = enviar(cliente, h, csv, simular=False)
    assert r.status_code == 200 and r.json()["aplicado"] is True
    sessao_db.expire_all()
    ciclo = sessao_db.query(coleta_models.Ciclo).filter_by(numero=4).one()
    assert (ciclo.data_inicio, ciclo.data_fim) == (date(2026, 3, 15), date(2026, 3, 28))
    assert contar(sessao_db, coleta_models.Coleta) == 3 + 3
    novo = sessao_db.query(coleta_models.Bairro).filter_by(nome="BAIRRO NOVO").one()
    assert sessao_db.get(coleta_models.Distrito, novo.distrito_id).nome == "Distrito Sanitário 2"
    assert sessao_db.query(coleta_models.Armadilha).filter_by(bairro_id=novo.id).count() == 2


def test_importar_de_novo_a_mesma_planilha_atualiza_e_nao_duplica(cliente, sessao_db, base):
    _, h = entrar_como(cliente, sessao_db, "analista")
    csv = csv_bytes("CENTRO-ARM1,15/03/2026,28/03/2026,25,1,CENTRO")
    enviar(cliente, h, csv, simular=False)
    corrigido = csv_bytes("CENTRO-ARM1,15/03/2026,28/03/2026,99,1,CENTRO")
    r = enviar(cliente, h, corrigido, simular=False)
    assert r.json()["ciclos"][0]["coletas_atualizadas"] == 1 and r.json()["ciclos"][0]["novo"] is False
    sessao_db.expire_all()
    assert contar(sessao_db, coleta_models.Ciclo) == 4 and contar(sessao_db, coleta_models.Coleta) == 4
    ultima = sessao_db.query(coleta_models.Coleta).order_by(coleta_models.Coleta.id.desc()).first()
    assert ultima.contagem_ovos == 99


def test_aceita_o_layout_das_planilhas_da_gevacz_csv_ponto_e_virgula_latin1(cliente, sessao_db, base):
    _, h = entrar_como(cliente, sessao_db, "analista")
    texto = (
        "ID;Ano;Ciclo;Data início ciclo;Data fim ciclo;Quantidade manual;Observações;Distrito;Bairro\n"
        "CENTRO-ARM1;2026;4;15/03/2026;28/03/2026;25;;1;CENTRO\n"
        "SÃO-01;2026;4;15/03/2026;28/03/2026;3;;1;SÃO JOSÉ\n"
    )
    # (1) lê Latin-1 e ';' -- e recusa código de armadilha com acento (formato restrito a A-Z, 0-9, _ - .)
    corpo = enviar(cliente, h, texto.encode("latin-1"), simular=True).json()
    assert corpo["total_erros"] == 1 and "código da armadilha" in corpo["erros"][0]["mensagem"]
    # (2) com o código limpo, o bairro acentuado é normalizado pro padrão do banco (sem acento, maiúsculas)
    corpo = enviar(cliente, h, texto.replace("SÃO-01", "SAO-01").encode("latin-1"), simular=True).json()
    assert corpo["total_erros"] == 0
    assert corpo["bairros_novos"] == [{"nome": "SAO JOSE", "distrito": 1}]
    assert corpo["ciclos"][0]["numero"] == 4


def test_importa_xlsx_com_datas_de_verdade(cliente, sessao_db, base):
    _, h = entrar_como(cliente, sessao_db, "analista")
    xlsx = xlsx_bytes(
        [
            ["ID", "Data início ciclo", "Data fim ciclo", "Quantidade manual", "Distrito", "Bairro"],
            ["CENTRO-ARM1", datetime(2026, 3, 15), datetime(2026, 3, 28), 25, 1, "CENTRO"],
            ["XLS-01", datetime(2026, 3, 15), datetime(2026, 3, 28), 4.0, 1, "CENTRO"],
        ]
    )
    r = enviar(cliente, h, xlsx, nome="nova.xlsx", simular=False)
    assert r.status_code == 200 and r.json()["aplicado"] is True and r.json()["coletas_a_gravar"] == 2


def test_datas_do_ciclo_vindas_do_formulario_quando_a_planilha_nao_tem(cliente, sessao_db, base):
    _, h = entrar_como(cliente, sessao_db, "analista")
    csv = csv_bytes("CENTRO-ARM1,,,25,,", cab="ID,Data início ciclo,Data fim ciclo,Quantidade manual,Distrito,Bairro\n")
    sem = enviar(cliente, h, csv)
    assert sem.json()["total_erros"] == 1 and "sem datas do ciclo" in sem.json()["erros"][0]["mensagem"]
    com = enviar(cliente, h, csv, data_inicio="2026-03-15", data_fim="2026-03-28")
    assert com.json()["total_erros"] == 0 and com.json()["ciclos"][0]["numero"] == 4


def test_linhas_sem_contagem_sao_ignoradas_e_nao_viram_zero(cliente, sessao_db, base):
    _, h = entrar_como(cliente, sessao_db, "analista")
    csv = csv_bytes("CENTRO-ARM1,15/03/2026,28/03/2026,25,1,CENTRO", "CENTRO-ARM1B,15/03/2026,28/03/2026,,1,CENTRO", ",,,,,")
    corpo = enviar(cliente, h, csv).json()
    assert corpo["linhas_ignoradas_sem_contagem"] == 1 and corpo["coletas_a_gravar"] == 1 and corpo["total_erros"] == 0


# ======================================================================== tudo ou nada
@pytest.mark.parametrize(
    "linha, trecho",
    [
        ("CENTRO-ARM1,15/03/2026,28/03/2026,abc,1,CENTRO", "inteiro"),
        ("CENTRO-ARM1,15/03/2026,28/03/2026,-5,1,CENTRO", "inteiro"),  # "-5" não é dígito puro
        ("CENTRO-ARM1,15/03/2026,28/03/2026,1.5,1,CENTRO", "inteiro"),
        ("CENTRO-ARM1,15/03/2026,28/03/2026,9999999,1,CENTRO", "faixa"),
        ("=1+1,15/03/2026,28/03/2026,5,1,CENTRO", "código"),  # injeção de fórmula
        ("@SUM(A1),15/03/2026,28/03/2026,5,1,CENTRO", "código"),
        ("CENTRO-ARM1,31/02/2026,28/03/2026,5,1,CENTRO", "data"),
        ("CENTRO-ARM1,15/03/2026,01/03/2026,5,1,CENTRO", "fim"),
        ("CENTRO-ARM1,15/03/2026,28/03/2026,5,1,<script>alert(1)</script>", "bairro"),
        ("CENTRO-ARM1,15/03/2026,28/03/2026,5,500,CENTRO", "distrito"),
        ("OUTRA-99,15/03/2026,28/03/2026,5,1,", "não informa o bairro"),  # armadilha nova sem bairro
        ("OUTRA-99,15/03/2026,28/03/2026,5,,BAIRRO SEM DISTRITO", "distrito"),
        ("CENTRO-ARM1,15/03/2026,28/03/2026,5,1,OUTRO BAIRRO", "pertence ao bairro"),
        ("CENTRO-ARM1,15/03/2026,,5,1,CENTRO", "duas datas"),
        ("CENTRO-ARM1,01/01/2026,15/01/2026,5,1,CENTRO", None),  # janela do ciclo 1 existente: ok, só atualiza
    ],
)
def test_linha_invalida_barra_a_importacao_inteira(cliente, sessao_db, base, linha, trecho):
    _, h = entrar_como(cliente, sessao_db, "analista")
    bom = "BOM-01,15/03/2026,28/03/2026,7,1,CENTRO"
    if trecho is None:
        assert enviar(cliente, h, csv_bytes(linha), simular=False).json()["aplicado"] is True
        return
    r = enviar(cliente, h, csv_bytes(bom, linha), simular=False)
    corpo = r.json()
    assert corpo["aplicado"] is False and corpo["total_erros"] >= 1
    assert any(trecho in e["mensagem"] for e in corpo["erros"]), corpo["erros"]
    # tudo ou nada: nem a linha boa foi gravada
    assert contar(sessao_db, coleta_models.Coleta) == 3 and contar(sessao_db, coleta_models.Ciclo) == 3
    assert sessao_db.query(coleta_models.Armadilha).filter_by(codigo="BOM-01").count() == 0


def test_armadilha_repetida_no_mesmo_ciclo_e_erro(cliente, sessao_db, base):
    _, h = entrar_como(cliente, sessao_db, "analista")
    csv = csv_bytes("CENTRO-ARM1,15/03/2026,28/03/2026,5,1,CENTRO", "CENTRO-ARM1,15/03/2026,28/03/2026,6,1,CENTRO")
    corpo = enviar(cliente, h, csv, simular=False).json()
    assert corpo["aplicado"] is False and "repetida" in corpo["erros"][0]["mensagem"]


def test_ciclo_anterior_ao_mais_recente_e_recusado(cliente, sessao_db, base):
    _, h = entrar_como(cliente, sessao_db, "analista")
    csv = csv_bytes("CENTRO-ARM1,01/12/2025,15/12/2025,5,1,CENTRO")  # antes do ciclo 3 (início em 31/01/2026)
    corpo = enviar(cliente, h, csv, simular=False).json()
    assert corpo["aplicado"] is False and "ordem cronológica" in corpo["erros"][0]["mensagem"]


def test_ciclo_novo_que_se_sobrepoe_gera_aviso_mas_nao_erro(cliente, sessao_db, base):
    _, h = entrar_como(cliente, sessao_db, "analista")
    csv = csv_bytes("CENTRO-ARM1,10/02/2026,25/02/2026,5,1,CENTRO")  # cruza o fim do ciclo 3 (14/02)
    corpo = enviar(cliente, h, csv).json()
    assert corpo["total_erros"] == 0 and len(corpo["avisos"]) == 1


def test_planilha_sem_cabecalho_reconhecivel(cliente, sessao_db, base):
    _, h = entrar_como(cliente, sessao_db, "analista")
    r = enviar(cliente, h, b"foo,bar\n1,2\n")
    assert r.status_code == 422 and "cabeçalho" in r.json()["detail"]


# ======================================================================== arquivo malicioso / limites
@pytest.mark.parametrize(
    "nome, conteudo, status",
    [
        ("dados.xls", b"qualquer", 415),  # formato antigo não aceito
        ("dados.exe", b"MZ\x90\x00", 415),
        ("dados", b"a,b", 415),
        ("dados.csv", b"ID,Q\x00uantidade\n", 415),  # binário disfarçado de CSV
        ("dados.xlsx", b"isto nao e um zip", 415),
        ("dados.xlsx", b"PK\x03\x04" + b"\x00" * 30, 415),  # cabeçalho de zip, mas zip inválido
    ],
)
def test_arquivos_de_formato_errado_sao_recusados(cliente, sessao_db, base, nome, conteudo, status):
    _, h = entrar_como(cliente, sessao_db, "analista")
    assert enviar(cliente, h, conteudo, nome=nome).status_code == status


def test_nome_de_arquivo_com_caminho_nao_vaza_pra_auditoria(cliente, sessao_db, base):
    _, h = entrar_como(cliente, sessao_db, "analista")
    enviar(cliente, h, csv_bytes("CENTRO-ARM1,15/03/2026,28/03/2026,25,1,CENTRO"), nome="../../etc/passwd.csv")
    detalhe = sessao_db.query(Auditoria).filter_by(acao="importacao_simulada").one().detalhe
    assert "passwd.csv" in detalhe and "../" not in detalhe


def test_arquivo_maior_que_o_limite_da_413(cliente, sessao_db, base, monkeypatch):
    _, h = entrar_como(cliente, sessao_db, "analista")
    monkeypatch.setattr(config, "UPLOAD_MAX_BYTES", 200)
    grande = csv_bytes(*[f"A{i:03d},15/03/2026,28/03/2026,1,1,CENTRO" for i in range(50)])
    assert enviar(cliente, h, grande).status_code == 413


def test_content_length_gigante_e_barrado_antes_de_ler_o_corpo(cliente, sessao_db, base):
    _, h = entrar_como(cliente, sessao_db, "analista")
    r = cliente.post(
        "/coleta/importar", headers={**h, "Content-Length": str(config.UPLOAD_MAX_BYTES + 10 * 1024 * 1024)}, content=b"x"
    )
    assert r.status_code == 413


def test_planilha_com_linhas_demais_da_413(cliente, sessao_db, base, monkeypatch):
    _, h = entrar_como(cliente, sessao_db, "analista")
    monkeypatch.setattr(config, "IMPORT_MAX_LINHAS", 5)
    grande = csv_bytes(*[f"A{i:03d},15/03/2026,28/03/2026,1,1,CENTRO" for i in range(60)])
    assert enviar(cliente, h, grande).status_code == 413


def test_xlsx_que_descompacta_enorme_zip_bomb_e_recusado(cliente, sessao_db, base, monkeypatch):
    _, h = entrar_como(cliente, sessao_db, "analista")
    monkeypatch.setattr(config, "XLSX_MAX_DESCOMPACTADO", 10_000)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/worksheets/sheet1.xml", b"0" * 5_000_000)  # 5 MB de zeros: comprime pra poucos KB
    assert enviar(cliente, h, buf.getvalue(), nome="bomba.xlsx").status_code == 413


def test_xlsx_com_entidades_xml_xxe_e_recusado_sem_500(cliente, sessao_db, base):
    _, h = entrar_como(cliente, sessao_db, "analista")
    original = xlsx_bytes([["ID", "Quantidade manual"], ["X1", 1]])
    entrada, saida = zipfile.ZipFile(io.BytesIO(original)), io.BytesIO()
    maldoso = (
        b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "AAAAAAAAAA"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;">]>'
        b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        b'<row r="1"><c r="A1" t="inlineStr"><is><t>&b;</t></is></c></row></sheetData></worksheet>'
    )
    with zipfile.ZipFile(saida, "w", zipfile.ZIP_DEFLATED) as z:
        for item in entrada.infolist():
            z.writestr(item, maldoso if item.filename == "xl/worksheets/sheet1.xml" else entrada.read(item.filename))
    r = enviar(cliente, h, saida.getvalue(), nome="xxe.xlsx")
    assert r.status_code == 422 and "Traceback" not in r.text


def test_importacao_com_datas_so_pela_metade_e_422(cliente, sessao_db, base):
    _, h = entrar_como(cliente, sessao_db, "analista")
    r = enviar(cliente, h, csv_bytes("CENTRO-ARM1,15/03/2026,28/03/2026,5,1,CENTRO"), data_inicio="2026-03-15")
    assert r.status_code == 422


def test_limite_de_importacoes_por_minuto_devolve_429(cliente, sessao_db, base):
    _, h = entrar_como(cliente, sessao_db, "analista")
    csv = csv_bytes("CENTRO-ARM1,15/03/2026,28/03/2026,25,1,CENTRO")
    codigos = [enviar(cliente, h, csv).status_code for _ in range(config.ESCRITA_PESADA_POR_MIN + 2)]
    assert codigos[: config.ESCRITA_PESADA_POR_MIN] == [200] * config.ESCRITA_PESADA_POR_MIN
    assert codigos[-1] == 429


def test_auditoria_da_importacao_guarda_hash_e_contagens_nunca_o_conteudo(cliente, sessao_db, base):
    _, h = entrar_como(cliente, sessao_db, "analista")
    enviar(cliente, h, csv_bytes("SEGREDO-01,15/03/2026,28/03/2026,25,1,CENTRO"), simular=False)
    linha = sessao_db.query(Auditoria).filter_by(acao="importacao_aplicada").one()
    assert len(__import__("json").loads(linha.detalhe)["sha256"]) == 64
    assert "SEGREDO-01" not in linha.detalhe


# ======================================================================== ponta a ponta
def test_nova_analise_importada_vira_o_ciclo_atual_e_dispara_alerta(cliente, sessao_db, base, monkeypatch):
    """O caminho completo: importar um ciclo novo com pico -> recalcular -> alerta de risco alto
    (o modelo de ML é trocado por um de mentira: aqui só se testa o encadeamento)."""
    monkeypatch.setattr("previsao.service.risco_rf.obter_modelo", lambda series: ModeloFalso("alto"))
    _, h = entrar_como(cliente, sessao_db, "admin")
    assert sessao_db.query(previsao_models.Alerta).count() == 0
    # histórico do CENTRO: 10, 10, 10. O ciclo novo vem com 100 (10x a média).
    enviar(cliente, h, csv_bytes("CENTRO-ARM1,15/03/2026,28/03/2026,100,1,CENTRO"), simular=False)
    assert cliente.post("/previsao/recalcular", headers=h).json() == {"bairros_recalculados": 1}
    alertas = cliente.get("/dashboard/central-de-alertas").json()
    assert len(alertas) == 1 and alertas[0]["contagem_atual"] == 100 and alertas[0]["razao"] == 10.0


def test_analise_parcial_nao_rebaixa_bairros_que_nao_foram_monitorados_no_ciclo_novo(cliente, sessao_db, base, monkeypatch):
    """Regressão: depois de importar um ciclo que cobre só UM bairro, os outros eram avaliados
    contra 0 ovos e viravam 'risco baixo' (falso). Cada bairro vale no seu último ciclo com coleta."""
    monkeypatch.setattr("previsao.service.risco_rf.obter_modelo", lambda series: ModeloFalso("alto"))
    norte_bairro, arm_norte = criar_bairro(sessao_db, "NORTE")
    arm_norte2 = coleta_models.Armadilha(codigo="NORTE-ARM2", bairro_id=norte_bairro.id)
    sessao_db.add(arm_norte2)
    sessao_db.flush()
    ciclo_n = lambda n: sessao_db.query(coleta_models.Ciclo).filter_by(numero=n).one()  # noqa: E731
    for n in (1, 2):
        registrar_contagem(sessao_db, arm_norte, ciclo_n(n), 10)
    registrar_contagem(sessao_db, arm_norte, ciclo_n(3), 10)
    registrar_contagem(sessao_db, arm_norte2, ciclo_n(3), 40)  # NORTE soma 50 no ciclo 3 (alto: 5x a média de 10)
    sessao_db.commit()
    _, h = entrar_como(cliente, sessao_db, "analista")

    enviar(cliente, h, csv_bytes("CENTRO-ARM1,15/03/2026,28/03/2026,100,1,CENTRO"), simular=False)  # ciclo 4 só do CENTRO
    cliente.post("/previsao/recalcular", headers=h)

    riscos = {r["bairro_id"]: r for r in cliente.get("/dashboard/risco-por-bairro").json()}
    centro = sessao_db.query(coleta_models.Bairro).filter_by(nome="CENTRO").one()
    norte = sessao_db.query(coleta_models.Bairro).filter_by(nome="NORTE").one()
    ciclo3 = sessao_db.query(coleta_models.Ciclo).filter_by(numero=3).one()
    ciclo4 = sessao_db.query(coleta_models.Ciclo).filter_by(numero=4).one()

    assert riscos[centro.id]["ciclo_id"] == ciclo4.id and riscos[centro.id]["nivel_risco"] == "alto"
    # NORTE não tem coleta no ciclo 4: continua avaliado no ciclo 3, com os 50 ovos de verdade (não 0)
    assert riscos[norte.id]["ciclo_id"] == ciclo3.id
    assert riscos[norte.id]["contagem_atual"] == 50 and riscos[norte.id]["nivel_risco"] != "baixo"


def test_bairro_que_nunca_teve_coleta_fica_indisponivel_no_ciclo_mais_recente(cliente, sessao_db, base):
    criar_bairro(sessao_db, "SEM-DADO")
    sessao_db.commit()
    _, h = entrar_como(cliente, sessao_db, "analista")
    cliente.post("/previsao/recalcular", headers=h)
    r = next(x for x in cliente.get("/dashboard/risco-por-bairro").json() if x["contagem_atual"] == 0)
    assert r["nivel_risco"] == "indisponivel"


# ======================================================================== integridade no banco
def test_banco_recusa_duas_contagens_da_mesma_armadilha_no_mesmo_ciclo(sessao_db, base):
    """A unicidade (armadilha, ciclo) é garantida pelo BANCO, não só pelo código."""
    from sqlalchemy.exc import IntegrityError

    _, armadilha = base
    ciclo = sessao_db.query(coleta_models.Ciclo).filter_by(numero=1).one()
    sessao_db.add(coleta_models.Coleta(armadilha_id=armadilha.id, ciclo_id=ciclo.id, contagem_ovos=1))
    with pytest.raises(IntegrityError):
        sessao_db.flush()
    sessao_db.rollback()


def test_ajuste_de_schema_cria_o_indice_em_banco_antigo_e_e_idempotente(tmp_path):
    """Banco criado ANTES do índice existir (como o ovitrampas.db real): a inicialização o acrescenta."""
    from sqlalchemy import create_engine, text

    from shared.ajustes_schema import aplicar_ajustes_de_schema

    engine = create_engine(f"sqlite:///{tmp_path / 'antigo.db'}")
    with engine.begin() as c:
        c.execute(text("CREATE TABLE coletas (id INTEGER PRIMARY KEY, armadilha_id INTEGER, ciclo_id INTEGER, contagem_ovos INTEGER)"))
        c.execute(text("INSERT INTO coletas (armadilha_id, ciclo_id, contagem_ovos) VALUES (1, 1, 5), (1, 2, 6)"))
    aplicar_ajustes_de_schema(engine)
    aplicar_ajustes_de_schema(engine)  # repetir não pode dar erro
    with engine.connect() as c:
        assert "ux_coletas_armadilha_ciclo" in [r[1] for r in c.execute(text("PRAGMA index_list('coletas')"))]
        assert c.execute(text("SELECT COUNT(*) FROM coletas")).scalar() == 2  # nenhum dado mexido


def test_ajuste_de_schema_nao_derruba_nem_apaga_quando_ha_duplicata(tmp_path, caplog):
    from sqlalchemy import create_engine, text

    from shared.ajustes_schema import aplicar_ajustes_de_schema

    engine = create_engine(f"sqlite:///{tmp_path / 'sujo.db'}")
    with engine.begin() as c:
        c.execute(text("CREATE TABLE coletas (id INTEGER PRIMARY KEY, armadilha_id INTEGER, ciclo_id INTEGER, contagem_ovos INTEGER)"))
        c.execute(text("INSERT INTO coletas (armadilha_id, ciclo_id, contagem_ovos) VALUES (1, 1, 5), (1, 1, 7)"))  # duplicata
    aplicar_ajustes_de_schema(engine)  # só avisa
    with engine.connect() as c:
        assert c.execute(text("SELECT COUNT(*) FROM coletas")).scalar() == 2
