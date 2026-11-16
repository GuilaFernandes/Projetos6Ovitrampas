"""Dependências do FastAPI: quem é o usuário (sessão em cookie HttpOnly), proteção CSRF
e `exige(permissao)` -- que fica em CADA rota (a checagem de verdade é aqui, no servidor;
o que o frontend esconde é só conveniência)."""
import secrets
from datetime import timedelta
from urllib.parse import urlparse

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from seguranca import config, service
from seguranca.models import Sessao, Usuario, agora_utc
from seguranca.permissoes import permissoes_do_papel
from shared.database import base_sintetica_disponivel, get_db, sessao_da_base

METODOS_SEGUROS = {"GET", "HEAD", "OPTIONS"}


def ip_do_cliente(request: Request) -> str:
    """IP de quem chamou. Só olha X-Forwarded-For se OVITRAMPAS_TRUST_PROXY estiver ligado
    (senão qualquer cliente forjaria o IP e furaria limite de taxa e trilha de auditoria)."""
    if config.CONFIAR_PROXY:
        encaminhado = request.headers.get("x-forwarded-for")
        if encaminhado:
            return encaminhado.split(",")[-1].strip()[:45]  # o que o NOSSO proxy acrescentou
    return request.client.host if request.client else "desconhecido"


def checar_origem(request: Request) -> None:
    """Defesa em profundidade contra CSRF: se o navegador mandou Origin, tem que ser o próprio site."""
    origem = request.headers.get("origin")
    if origem and urlparse(origem).netloc != request.headers.get("host", ""):
        raise HTTPException(status_code=403, detail="Origem não permitida.")


def _checar_csrf(request: Request, sessao: Sessao) -> None:
    checar_origem(request)
    enviado = request.headers.get(config.CABECALHO_CSRF, "")
    if not secrets.compare_digest(enviado.encode(), sessao.csrf_token.encode()):
        raise HTTPException(status_code=403, detail="Token CSRF ausente ou inválido.")


def sessao_qualquer(request: Request, db: Session = Depends(get_db)) -> Sessao:
    """Sessão válida, COM ou SEM a 2ª etapa feita. Só as rotas de MFA e o logout usam isto."""
    sessao = service.validar_sessao(db, request.cookies.get(config.COOKIE_SESSAO))
    if sessao is None:
        raise HTTPException(status_code=401, detail="Não autenticado.")
    if request.method not in METODOS_SEGUROS:
        _checar_csrf(request, sessao)
    return sessao


def sessao_pre_mfa(sessao: Sessao = Depends(sessao_qualquer)) -> Sessao:
    """Sessão em que só a senha foi conferida (falta a verificação em duas etapas)."""
    if sessao.mfa_ok:
        raise HTTPException(status_code=409, detail="A verificação em duas etapas já foi concluída.")
    return sessao


def sessao_atual(sessao: Sessao = Depends(sessao_qualquer)) -> Sessao:
    """Sessão COMPLETA: senha + 2ª etapa. É a que protege todas as rotas de dado."""
    if not sessao.mfa_ok:
        raise HTTPException(status_code=401, detail="Verificação em duas etapas pendente.")
    return sessao


def base_da_sessao(sessao: Sessao) -> str:
    """Base de dados que ESTA pessoa enxerga. Só admin pode estar na sintética, e só se ela existir;
    qualquer outra situação cai na real (falha pro lado seguro)."""
    if sessao.base == "sintetica" and sessao.usuario.papel == "admin" and base_sintetica_disponivel():
        return "sintetica"
    return "real"


def get_db_dados(request: Request, sessao: Sessao = Depends(sessao_atual)):
    """Sessão do banco de DADOS (ovos, ciclos, risco, alertas) da base escolhida pela sessão.
    Usuários, sessões e auditoria não passam por aqui: ficam sempre no banco real."""
    base = base_da_sessao(sessao)
    request.state.base_ativa = base
    db = sessao_da_base(base)
    try:
        yield db
    finally:
        db.close()


def usuario_atual(sessao: Sessao = Depends(sessao_atual)) -> Usuario:
    return sessao.usuario


def exige(permissao: str):
    """Dependência de rota: só deixa passar quem tem a permissão. Registra tentativas negadas."""

    def dependencia(
        request: Request, sessao: Sessao = Depends(sessao_atual), db: Session = Depends(get_db)
    ) -> Usuario:
        usuario = sessao.usuario
        if usuario.troca_senha_obrigatoria:
            raise HTTPException(status_code=403, detail="Troca de senha obrigatória antes de continuar.")
        if permissao not in permissoes_do_papel(usuario.papel):
            service.registrar_auditoria(
                db, "acesso_negado", usuario=usuario, ip=ip_do_cliente(request), sucesso=False,
                detalhe={"permissao": permissao, "rota": request.url.path, "metodo": request.method},
            )
            raise HTTPException(status_code=403, detail="Você não tem permissão para esta ação.")
        return usuario

    return dependencia


def exige_recente(permissao: str):
    """Como `exige`, mas pra ações CRÍTICAS: além da permissão, o 2º fator precisa ter sido confirmado há
    pouco (step-up). Sessão roubada/esquecida aberta não consegue, por exemplo, criar um administrador."""
    base = exige(permissao)

    def dependencia(usuario: Usuario = Depends(base), sessao: Sessao = Depends(sessao_atual)) -> Usuario:
        confirmado = sessao.mfa_confirmado_em
        if confirmado is None or agora_utc() - confirmado > timedelta(minutes=config.MFA_REAUTENTICAR_MIN):
            raise HTTPException(
                status_code=403,
                detail="Reautenticação necessária: confirme o código do aplicativo para continuar.",
            )
        return usuario

    return dependencia


def pode_no_distrito(usuario: Usuario, distrito_id: int) -> bool:
    """Supervisor com distrito definido só age no próprio distrito; os demais, em qualquer um."""
    return usuario.distrito_id is None or usuario.distrito_id == distrito_id
