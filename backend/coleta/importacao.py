"""Importação de NOVAS análises de ovitrampas a partir de planilha (.csv ou .xlsx).

É o jeito de trazer dado novo da GEVACZ sem mexer no banco na mão: cada planilha vira um
(ou mais) ciclo novo + as contagens por armadilha. Aceita direto o layout das planilhas do
cliente ("ContagemOvos CICLO ... .xlsx": colunas ID, Data início ciclo, Data fim ciclo,
Quantidade manual, Bairro, Distrito) e variações óbvias dos nomes de coluna.

Fluxo em duas etapas, pelo MESMO caminho de código (então a prévia não mente):
  simular=True  -> lê, valida tudo, devolve o plano (o que seria criado/atualizado/recusado)
  simular=False -> se não houver nenhum erro, aplica numa única transação (tudo ou nada)

Defesas (ver docs/seguranca.md): limite de tamanho e de linhas, zip-bomb em .xlsx, parser
XML endurecido (defusedxml), validação linha a linha (tipo, faixa, formato do código),
nenhuma fórmula é avaliada (data_only) e nada do arquivo vira SQL ou HTML sem escape.
"""
import csv
import io
import re
import unicodedata
import zipfile
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy.orm import Session

from coleta import models
from coleta.service import (
    ErroColeta,
    ciclo_mais_recente,
    proximo_numero_de_ciclo,
    validar_janela_de_ciclo,
)
from seguranca import config

MAX_ERROS_NA_RESPOSTA = 200
LINHAS_PARA_ACHAR_CABECALHO = 20
CONTAGEM_MAX = 100_000
_CODIGO_RE = re.compile(r"^[A-Z0-9][A-Z0-9_\-. ]{0,59}$")
_DISTRITO_RE = re.compile(r"^Distrito Sanitário (\d+)$")
# nome de bairro (já em maiúsculas e sem acento): letras, números e pontuação comum de nome próprio
_BAIRRO_RE = re.compile(r"^[A-Z0-9][A-Z0-9 .'\-/()&]{0,79}$")

# nome de coluna (sem acento/símbolo/caixa) -> campo interno
_ALIASES = {
    "armadilha": {"id", "armadilha", "armadilhacodigo", "codigoarmadilha", "codigo", "idovt", "codarmadilha"},
    "contagem": {"quantidademanual", "contagem", "contagemovos", "ovos", "numeroovos", "qtdovos", "quantidade"},
    "data_inicio": {"datainiciociclo", "datainicio", "iniciociclo", "inicio", "inicioperiodo"},
    "data_fim": {"datafimciclo", "datafim", "fimciclo", "fim", "fimperiodo"},
    "bairro": {"bairro", "nomebairro"},
    "distrito": {"distrito", "distritosanitario", "ds", "coddistrito"},
}
_FORMATOS_DATA = ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%y")


def _sem_acento(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c))


def _chave_coluna(titulo) -> str:
    return re.sub(r"[^a-z0-9]", "", _sem_acento(str(titulo or "")).lower())


def normalizar_nome_bairro(nome: str) -> str:
    """Mesmo padrão dos bairros já cadastrados: MAIÚSCULAS, sem acento, espaços colapsados."""
    return re.sub(r"\s+", " ", _sem_acento(str(nome)).strip()).upper()


def nome_do_distrito(codigo: int) -> str:
    return f"Distrito Sanitário {codigo}"


# --------------------------------------------------------------------------------------
# Leitura do arquivo (CSV / XLSX) -> matriz de células
# --------------------------------------------------------------------------------------
def _ler_csv(conteudo: bytes) -> list[list]:
    if b"\x00" in conteudo:
        raise ErroColeta("O arquivo não parece ser um CSV de texto.", status=415)
    for codificacao in ("utf-8-sig", "cp1252"):
        try:
            texto = conteudo.decode(codificacao)
            break
        except UnicodeDecodeError:
            continue
    else:  # pragma: no cover -- cp1252 decodifica quase tudo
        raise ErroColeta("Não consegui ler o texto do CSV (use UTF-8).", status=415)

    primeira = texto.split("\n", 1)[0]
    separador = max((";", ",", "\t"), key=primeira.count)
    linhas = []
    for linha in csv.reader(io.StringIO(texto), delimiter=separador):
        linhas.append(linha)
        if len(linhas) > config.IMPORT_MAX_LINHAS + LINHAS_PARA_ACHAR_CABECALHO:
            raise ErroColeta(f"O arquivo passa de {config.IMPORT_MAX_LINHAS} linhas.", status=413)
    return linhas


def _ler_xlsx(conteudo: bytes) -> list[list]:
    if conteudo[:4] != b"PK\x03\x04" or not zipfile.is_zipfile(io.BytesIO(conteudo)):
        raise ErroColeta("O arquivo não é um .xlsx válido.", status=415)
    with zipfile.ZipFile(io.BytesIO(conteudo)) as z:
        partes = z.infolist()
        if len(partes) > 300 or sum(p.file_size for p in partes) > config.XLSX_MAX_DESCOMPACTADO:
            raise ErroColeta("Planilha grande demais depois de descompactada.", status=413)

    from openpyxl import load_workbook  # import tardio: só quem importa planilha paga o custo

    wb = None
    try:
        wb = load_workbook(io.BytesIO(conteudo), read_only=True, data_only=True)  # data_only: não avalia fórmula
        linhas = []
        for linha in wb.worksheets[0].iter_rows(values_only=True):
            linhas.append(list(linha))
            if len(linhas) > config.IMPORT_MAX_LINHAS + LINHAS_PARA_ACHAR_CABECALHO:
                raise ErroColeta(f"O arquivo passa de {config.IMPORT_MAX_LINHAS} linhas.", status=413)
        return linhas
    except ErroColeta:
        raise
    except Exception:
        # XML malicioso (entidades/XXE barradas pelo defusedxml), zip corrompido, planilha
        # protegida... qualquer falha do parser vira "arquivo inválido", nunca 500 com detalhe.
        raise ErroColeta("Não consegui ler a planilha (arquivo corrompido, protegido ou malformado).", status=422)
    finally:
        if wb is not None:
            wb.close()


def ler_planilha(nome_arquivo: str, conteudo: bytes) -> list[list]:
    extensao = nome_arquivo.lower().rsplit(".", 1)[-1] if "." in nome_arquivo else ""
    if extensao == "csv":
        return _ler_csv(conteudo)
    if extensao == "xlsx":
        return _ler_xlsx(conteudo)
    raise ErroColeta("Formato não aceito. Envie um arquivo .csv ou .xlsx (planilhas .xls antigas: salve como .xlsx).", status=415)


def _achar_cabecalho(matriz: list[list]) -> tuple[int, dict[str, int]]:
    for i, linha in enumerate(matriz[:LINHAS_PARA_ACHAR_CABECALHO]):
        colunas: dict[str, int] = {}
        for j, titulo in enumerate(linha):
            chave = _chave_coluna(titulo)
            for campo, apelidos in _ALIASES.items():
                if chave in apelidos and campo not in colunas:
                    colunas[campo] = j
        if "armadilha" in colunas and "contagem" in colunas:
            return i, colunas
    raise ErroColeta(
        "Não achei o cabeçalho. A planilha precisa ter ao menos as colunas da armadilha (ex.: ID) e "
        "da contagem (ex.: Quantidade manual).", status=422,
    )


# --------------------------------------------------------------------------------------
# Conversão de valores
# --------------------------------------------------------------------------------------
class _ValorInvalido(Exception):
    pass


def _vazio(v) -> bool:
    return v is None or (isinstance(v, str) and v.strip() == "")


def _como_inteiro(v) -> int:
    if isinstance(v, bool):
        raise _ValorInvalido("contagem inválida")
    if isinstance(v, int):
        return v
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, str) and re.fullmatch(r"\d+([.,]0+)?", v.strip()):
        return int(re.split(r"[.,]", v.strip())[0])
    raise _ValorInvalido("precisa ser um número inteiro")


def _como_data(v) -> date:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip()
    for formato in _FORMATOS_DATA:
        try:
            return datetime.strptime(s, formato).date()
        except ValueError:
            continue
    raise _ValorInvalido("data inválida (use dd/mm/aaaa ou aaaa-mm-dd)")


@dataclass
class _Linha:
    numero: int  # número da linha NA PLANILHA (pra mensagem de erro)
    codigo: str
    contagem: int
    janela: tuple[date, date]
    bairro: str | None
    distrito: int | None


def _interpretar(matriz, janela_padrao) -> tuple[list[_Linha], list[dict], int]:
    """-> (linhas válidas, erros, quantidade de linhas ignoradas por estarem sem contagem)"""
    cab, col = _achar_cabecalho(matriz)
    linhas, erros, ignoradas = [], [], 0

    def erro(numero, mensagem):
        erros.append({"linha": numero, "mensagem": mensagem})

    def celula(linha, campo):
        j = col.get(campo)
        return linha[j] if j is not None and j < len(linha) else None

    for i in range(cab + 1, len(matriz)):
        bruta, numero = matriz[i], i + 1
        if all(_vazio(c) for c in bruta):
            continue

        # contagem em branco = armadilha não coletada (imóvel fechado, palheta extraviada...):
        # não é "zero ovos", então não vira coleta.
        if _vazio(celula(bruta, "contagem")):
            ignoradas += 1
            continue

        codigo = re.sub(r"\s+", " ", str(celula(bruta, "armadilha") or "")).strip().upper()
        if not _CODIGO_RE.match(codigo):
            erro(numero, "código da armadilha vazio ou com caracteres inválidos")
            continue
        try:
            contagem = _como_inteiro(celula(bruta, "contagem"))
        except _ValorInvalido as exc:
            erro(numero, f"contagem: {exc}")
            continue
        if not 0 <= contagem <= CONTAGEM_MAX:
            erro(numero, f"contagem fora da faixa (0 a {CONTAGEM_MAX})")
            continue

        try:
            ini, fim = celula(bruta, "data_inicio"), celula(bruta, "data_fim")
            if _vazio(ini) != _vazio(fim):
                raise _ValorInvalido("informe as duas datas do ciclo (início e fim) ou nenhuma")
            janela = (_como_data(ini), _como_data(fim)) if not _vazio(ini) else janela_padrao
            if janela is None:
                raise _ValorInvalido("sem datas do ciclo: coloque as colunas de início/fim ou preencha as datas no formulário")
            validar_janela_de_ciclo(*janela)

            bairro = None if _vazio(celula(bruta, "bairro")) else normalizar_nome_bairro(celula(bruta, "bairro"))
            if bairro is not None and not _BAIRRO_RE.match(bairro):
                raise _ValorInvalido("nome de bairro com caracteres inválidos ou grande demais")
            distrito = None
            if not _vazio(celula(bruta, "distrito")):
                distrito = _como_inteiro(celula(bruta, "distrito"))
                if not 1 <= distrito <= 99:
                    raise _ValorInvalido("distrito fora da faixa (1 a 99)")
        except (_ValorInvalido, ErroColeta) as exc:
            erro(numero, str(exc))
            continue

        linhas.append(_Linha(numero, codigo, contagem, janela, bairro, distrito))
    return linhas, erros, ignoradas


# --------------------------------------------------------------------------------------
# Planejamento (lê o banco, não grava) e aplicação
# --------------------------------------------------------------------------------------
def _planejar(db: Session, linhas: list[_Linha], erros: list[dict]) -> dict:
    """Cruza as linhas com o banco. Acrescenta em `erros` o que não pode entrar e devolve o plano."""
    armadilhas = {a.codigo.upper(): a for a in db.query(models.Armadilha).all()}
    bairros_por_id = {b.id: b for b in db.query(models.Bairro).all()}
    bairros_por_nome = {normalizar_nome_bairro(b.nome): b for b in bairros_por_id.values()}
    distritos_por_id = {d.id: d for d in db.query(models.Distrito).all()}
    distritos_por_nome = {d.nome: d for d in distritos_por_id.values()}
    ciclos_existentes = {(c.data_inicio, c.data_fim): c for c in db.query(models.Ciclo).all()}
    ultimo = ciclo_mais_recente(db)

    def erro(l: _Linha, mensagem: str):
        erros.append({"linha": l.numero, "mensagem": mensagem})

    # 1) janelas novas: ordem cronológica e numeração a partir do próximo número livre
    janelas_novas = sorted({l.janela for l in linhas if l.janela not in ciclos_existentes})
    numeros_novos, proximo = {}, proximo_numero_de_ciclo(db)
    janelas_recusadas = set()
    for janela in janelas_novas:
        if ultimo and janela[0] < ultimo.data_inicio:
            janelas_recusadas.add(janela)
            for l in (x for x in linhas if x.janela == janela):
                erro(
                    l,
                    f"o ciclo {janela[0]:%d/%m/%Y}–{janela[1]:%d/%m/%Y} começa antes do mais recente já cadastrado "
                    f"(nº {ultimo.numero}, início {ultimo.data_inicio:%d/%m/%Y}); ciclos novos seguem a ordem cronológica",
                )
            continue
        numeros_novos[janela] = proximo
        proximo += 1

    avisos = []
    for janela in numeros_novos:  # ciclo novo que se sobrepõe a um já existente (datas "quase iguais")
        for (ini, fim), c in ciclos_existentes.items():
            if janela[0] <= fim and ini <= janela[1]:
                avisos.append(f"O ciclo novo {janela[0]:%d/%m/%Y}–{janela[1]:%d/%m/%Y} se sobrepõe ao ciclo nº {c.numero}. Confira as datas.")
                break

    # 2) armadilhas / bairros / distritos
    armadilhas_novas: dict[str, dict] = {}
    bairros_novos: dict[str, dict] = {}
    distritos_novos: set[int] = set()
    validas, vistos = [], {}

    for l in linhas:
        if l.janela in janelas_recusadas:
            continue
        chave = (l.codigo, l.janela)
        if chave in vistos:
            erro(l, f"armadilha {l.codigo} repetida neste ciclo (já na linha {vistos[chave]})")
            continue

        existente = armadilhas.get(l.codigo)
        if existente is not None:
            bairro_atual = bairros_por_id[existente.bairro_id]
            if l.bairro and l.bairro != normalizar_nome_bairro(bairro_atual.nome):
                erro(l, f"a armadilha {l.codigo} pertence ao bairro {bairro_atual.nome}, e a planilha diz {l.bairro}")
                continue
        else:
            nova = armadilhas_novas.get(l.codigo)
            if nova is None:
                if not l.bairro:
                    erro(l, f"armadilha {l.codigo} não existe e a linha não informa o bairro pra cadastrá-la")
                    continue
                bairro = bairros_por_nome.get(l.bairro)
                if bairro is not None:
                    # só dá pra conferir o distrito quando o cadastrado segue o padrão "Distrito Sanitário N"
                    padrao = _DISTRITO_RE.match(distritos_por_id[bairro.distrito_id].nome)
                    if l.distrito is not None and padrao and int(padrao.group(1)) != l.distrito:
                        erro(l, f"o bairro {l.bairro} já pertence a outro distrito que não o {l.distrito}")
                        continue
                else:
                    if l.distrito is None:
                        erro(l, f"bairro {l.bairro} é novo e a linha não informa o distrito")
                        continue
                    anterior = bairros_novos.get(l.bairro)
                    if anterior and anterior["distrito"] != l.distrito:
                        erro(l, f"o bairro novo {l.bairro} aparece com dois distritos diferentes")
                        continue
                    bairros_novos.setdefault(l.bairro, {"nome": l.bairro, "distrito": l.distrito})
                    if nome_do_distrito(l.distrito) not in distritos_por_nome:
                        distritos_novos.add(l.distrito)
                armadilhas_novas[l.codigo] = {"codigo": l.codigo, "bairro": l.bairro, "distrito": l.distrito}
            elif nova["bairro"] != l.bairro:
                erro(l, f"a armadilha nova {l.codigo} aparece com bairros diferentes na planilha")
                continue

        vistos[chave] = l.numero
        validas.append(l)

    # 3) coletas novas x atualizadas (só dá pra existir coleta antiga se armadilha e ciclo já existem)
    ja_tem = set()
    ids_ciclos = [c.id for (j, c) in ciclos_existentes.items() if j in {l.janela for l in validas}]
    if ids_ciclos:
        ja_tem = {
            (a, c)
            for a, c in db.query(models.Coleta.armadilha_id, models.Coleta.ciclo_id)
            .filter(models.Coleta.ciclo_id.in_(ids_ciclos))
            .all()
        }

    resumo_ciclos: dict[tuple, dict] = {}
    for l in validas:
        c = ciclos_existentes.get(l.janela)
        item = resumo_ciclos.setdefault(
            l.janela,
            {
                "data_inicio": l.janela[0].isoformat(),
                "data_fim": l.janela[1].isoformat(),
                "numero": c.numero if c else numeros_novos[l.janela],
                "novo": c is None,
                "coletas_novas": 0,
                "coletas_atualizadas": 0,
            },
        )
        a = armadilhas.get(l.codigo)
        atualiza = bool(c and a and (a.id, c.id) in ja_tem)
        item["coletas_atualizadas" if atualiza else "coletas_novas"] += 1

    return {
        "validas": validas,
        "numeros_novos": numeros_novos,
        "armadilhas_novas": list(armadilhas_novas.values()),
        "bairros_novos": list(bairros_novos.values()),
        "distritos_novos": sorted(distritos_novos),
        "ciclos": sorted(resumo_ciclos.values(), key=lambda x: x["numero"]),
        "avisos": avisos,
    }


def _aplicar(db: Session, plano: dict) -> None:
    """Grava tudo numa transação só; qualquer falha desfaz o conjunto."""
    distritos = {d.nome: d for d in db.query(models.Distrito).all()}
    for cod in plano["distritos_novos"]:
        d = models.Distrito(nome=nome_do_distrito(cod))
        db.add(d)
        distritos[d.nome] = d
    db.flush()

    bairros = {normalizar_nome_bairro(b.nome): b for b in db.query(models.Bairro).all()}
    for b in plano["bairros_novos"]:
        novo = models.Bairro(nome=b["nome"], distrito_id=distritos[nome_do_distrito(b["distrito"])].id)
        db.add(novo)
        bairros[b["nome"]] = novo
    db.flush()

    armadilhas = {a.codigo.upper(): a for a in db.query(models.Armadilha).all()}
    for a in plano["armadilhas_novas"]:
        nova = models.Armadilha(codigo=a["codigo"], bairro_id=bairros[a["bairro"]].id)
        db.add(nova)
        armadilhas[a["codigo"]] = nova
    db.flush()

    ciclos = {(c.data_inicio, c.data_fim): c for c in db.query(models.Ciclo).all()}
    for janela, numero in sorted(plano["numeros_novos"].items(), key=lambda kv: kv[1]):
        c = models.Ciclo(numero=numero, data_inicio=janela[0], data_fim=janela[1])
        db.add(c)
        ciclos[janela] = c
    db.flush()

    ids_ciclos = {ciclos[l.janela].id for l in plano["validas"]}
    existentes = {
        (c.armadilha_id, c.ciclo_id): c
        for c in db.query(models.Coleta).filter(models.Coleta.ciclo_id.in_(ids_ciclos)).all()
    }
    for l in plano["validas"]:
        a, c = armadilhas[l.codigo], ciclos[l.janela]
        atual = existentes.get((a.id, c.id))
        if atual is None:
            db.add(models.Coleta(armadilha_id=a.id, ciclo_id=c.id, contagem_ovos=l.contagem))
        else:
            atual.contagem_ovos = l.contagem
    db.commit()


def importar(
    db: Session,
    nome_arquivo: str,
    conteudo: bytes,
    *,
    janela_padrao: tuple[date, date] | None,
    simular: bool,
) -> dict:
    """Devolve um dicionário JSON-ável: `aplicado` (bool), `erros`, `ciclos`, contagens..."""
    if janela_padrao is not None:
        validar_janela_de_ciclo(*janela_padrao)

    matriz = ler_planilha(nome_arquivo, conteudo)
    linhas, erros, ignoradas = _interpretar(matriz, janela_padrao)
    total_lidas = len(linhas) + len(erros) + ignoradas
    plano = _planejar(db, linhas, erros)

    resposta = {
        "aplicado": False,
        "simulacao": simular,
        "linhas_lidas": total_lidas,
        "linhas_ignoradas_sem_contagem": ignoradas,
        "coletas_a_gravar": len(plano["validas"]),
        "ciclos": plano["ciclos"],
        "armadilhas_novas": plano["armadilhas_novas"][:MAX_ERROS_NA_RESPOSTA],
        "total_armadilhas_novas": len(plano["armadilhas_novas"]),
        "bairros_novos": plano["bairros_novos"],
        "distritos_novos": plano["distritos_novos"],
        "avisos": plano["avisos"],
        "total_erros": len(erros),
        "erros": sorted(erros, key=lambda e: e["linha"])[:MAX_ERROS_NA_RESPOSTA],
    }
    if not plano["validas"] and not erros:
        resposta["erros"] = [{"linha": 0, "mensagem": "Nenhuma linha com contagem para importar."}]
        resposta["total_erros"] = 1
        return resposta
    if simular or erros:
        return resposta  # com erro, nada é gravado (tudo ou nada)

    try:
        _aplicar(db, plano)
    except Exception:
        db.rollback()
        raise
    resposta["aplicado"] = True
    return resposta
