"""Rotas de autenticação, gestão de usuários (admin) e consulta à trilha de auditoria."""
import hashlib

from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile
from sqlalchemy.orm import Session

from coleta import models as coleta_models
from seguranca import config, estego, service
from seguranca.deps import base_da_sessao, checar_origem, exige, exige_recente, ip_do_cliente, sessao_atual, sessao_pre_mfa, sessao_qualquer
from seguranca.models import Auditoria, Sessao, Usuario, agora_utc
from seguranca.permissoes import GERIR_USUARIOS, PAPEIS, VER_AUDITORIA, permissoes_do_papel
from seguranca.schemas import (
    AuditoriaOut,
    BaseIn,
    LoginIn,
    LoginOut,
    MeOut,
    MfaCadastroOut,
    MfaCodigoIn,
    MfaCodigosOut,
    MfaConcluidaOut,
    TrocarSenhaIn,
    UsuarioCreate,
    UsuarioOut,
    UsuarioUpdate,
)
from shared.database import base_sintetica_disponivel, get_db

router = APIRouter(tags=["seguranca"])


def _me(usuario: Usuario, sessao: Sessao) -> MeOut:
    return MeOut(
        id=usuario.id,
        username=usuario.username,
        nome=usuario.nome,
        papel=usuario.papel,
        distrito_id=usuario.distrito_id,
        troca_senha_obrigatoria=usuario.troca_senha_obrigatoria,
        mfa_ativo=usuario.mfa_ativo,
        base_ativa=base_da_sessao(sessao),
        bases_disponiveis=["real", "sintetica"] if usuario.papel == "admin" and base_sintetica_disponivel() else ["real"],
        permissoes=sorted(permissoes_do_papel(usuario.papel)),
        csrf_token=sessao.csrf_token,
    )


def _usuario_out(u: Usuario) -> UsuarioOut:
    return UsuarioOut(
        id=u.id, username=u.username, nome=u.nome, papel=u.papel, distrito_id=u.distrito_id, ativo=u.ativo,
        troca_senha_obrigatoria=u.troca_senha_obrigatoria, mfa_ativo=u.mfa_ativo,
        bloqueado=bool(u.bloqueado_ate and u.bloqueado_ate > agora_utc()),
        ultimo_login_em=u.ultimo_login_em, criado_em=u.criado_em,
    )


def _erro(exc: service.ErroNegocio) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.mensagem)


# --------------------------------------------------------------------------------------
# Autenticação
# --------------------------------------------------------------------------------------
def _definir_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=config.COOKIE_SESSAO,
        value=token,
        max_age=config.SESSAO_MAX_HORAS * 3600,
        httponly=True,  # JavaScript da página não lê o cookie (mitiga roubo por XSS)
        secure=config.HTTPS,
        samesite="strict",  # o navegador não manda o cookie em requisição vinda de outro site
        path="/",
    )


@router.post("/auth/login", response_model=LoginOut)
def login(dados: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    """1ª etapa: só a senha. Devolve uma PRÉ-sessão (não abre nenhuma rota de dado): falta a
    verificação em duas etapas (/auth/mfa/verificar, ou /auth/mfa/iniciar + /confirmar no 1º acesso)."""
    checar_origem(request)
    ip = ip_do_cliente(request)
    if not service.limitador_login_ip.permitir(ip):
        service.registrar_auditoria(db, "login_taxa_excedida", username=dados.username, ip=ip, sucesso=False)
        raise HTTPException(
            status_code=429,
            detail="Muitas tentativas de acesso. Aguarde alguns minutos e tente de novo.",
            headers={"Retry-After": str(config.LOGIN_IP_JANELA_S)},
        )
    try:
        usuario, token, sessao = service.autenticar(
            db, dados.username, dados.senha, ip=ip, user_agent=request.headers.get("user-agent")
        )
    except service.ErroLogin:
        raise HTTPException(status_code=401, detail="Usuário ou senha inválidos.")

    _definir_cookie(response, token)
    return LoginOut(mfa_etapa="verificar" if usuario.mfa_ativo else "configurar", csrf_token=sessao.csrf_token)


# --- verificação em duas etapas -----------------------------------------------------
def _limitar_mfa(usuario: Usuario, request: Request, db: Session) -> None:
    ip = ip_do_cliente(request)
    if not service.limitador_mfa.permitir(f"u{usuario.id}"):
        service.registrar_auditoria(db, "mfa_taxa_excedida", usuario=usuario, ip=ip, sucesso=False)
        raise HTTPException(
            status_code=429, detail="Muitas tentativas de código. Aguarde alguns minutos e tente de novo.",
            headers={"Retry-After": str(config.MFA_TENTATIVAS_JANELA_S)},
        )


@router.post("/auth/mfa/iniciar", response_model=MfaCadastroOut)
def mfa_iniciar(request: Request, sessao: Sessao = Depends(sessao_pre_mfa), db: Session = Depends(get_db)):
    """Primeiro acesso: gera o segredo e o QR code pra cadastrar no app autenticador."""
    usuario = sessao.usuario
    _limitar_mfa(usuario, request, db)
    try:
        dados = service.iniciar_mfa(db, usuario)
    except service.ErroNegocio as exc:
        raise _erro(exc)
    service.registrar_auditoria(db, "mfa_cadastro_iniciado", usuario=usuario, ip=ip_do_cliente(request))
    return dados


def _concluir(response: Response, request: Request, db: Session, pre: Sessao, usuario: Usuario, codigos: list[str] | None) -> MfaConcluidaOut:
    token, sessao = service.promover_sessao(
        db, pre, usuario, ip=ip_do_cliente(request), user_agent=request.headers.get("user-agent")
    )
    _definir_cookie(response, token)
    return MfaConcluidaOut(csrf_token=sessao.csrf_token, codigos_recuperacao=codigos)


@router.post("/auth/mfa/confirmar", response_model=MfaConcluidaOut)
def mfa_confirmar(
    dados: MfaCodigoIn, request: Request, response: Response,
    sessao: Sessao = Depends(sessao_pre_mfa), db: Session = Depends(get_db),
):
    """Confirma o cadastro com o 1º código do app. Devolve os códigos de recuperação UMA vez."""
    usuario = sessao.usuario
    _limitar_mfa(usuario, request, db)
    try:
        codigos = service.confirmar_mfa(db, usuario, dados.codigo, ip=ip_do_cliente(request))
    except service.ErroLogin:
        raise HTTPException(status_code=401, detail="Código inválido. Confira a hora do celular e tente de novo.")
    except service.ErroNegocio as exc:
        raise _erro(exc)
    return _concluir(response, request, db, sessao, usuario, codigos)


@router.post("/auth/mfa/verificar", response_model=MfaConcluidaOut)
def mfa_verificar(
    dados: MfaCodigoIn, request: Request, response: Response,
    sessao: Sessao = Depends(sessao_pre_mfa), db: Session = Depends(get_db),
):
    """2ª etapa do login: código do app ou código de recuperação."""
    usuario = sessao.usuario
    if not usuario.mfa_ativo:
        raise HTTPException(status_code=409, detail="Cadastre a verificação em duas etapas primeiro.")
    _limitar_mfa(usuario, request, db)
    try:
        service.verificar_mfa(db, usuario, dados.codigo, ip=ip_do_cliente(request))
    except service.ErroLogin:
        raise HTTPException(status_code=401, detail="Código inválido.")
    return _concluir(response, request, db, sessao, usuario, None)


@router.post("/auth/mfa/novos-codigos", response_model=MfaCodigosOut)
def mfa_novos_codigos(
    dados: MfaCodigoIn, request: Request, sessao: Sessao = Depends(sessao_atual), db: Session = Depends(get_db)
):
    usuario = sessao.usuario
    _limitar_mfa(usuario, request, db)
    try:
        codigos = service.gerar_novos_codigos(db, usuario, dados.codigo, ip=ip_do_cliente(request))
    except service.ErroNegocio as exc:
        raise _erro(exc)
    return MfaCodigosOut(codigos_recuperacao=codigos)


@router.post("/auth/base", response_model=MeOut)
def trocar_base(
    dados: BaseIn, request: Request, sessao: Sessao = Depends(sessao_atual),
    usuario: Usuario = Depends(exige(GERIR_USUARIOS)), db: Session = Depends(get_db),
):
    """Alterna ESTA sessão entre a base real e a sintética (só admin). Não mexe nos dados de ninguém."""
    if dados.base == "sintetica" and not base_sintetica_disponivel():
        raise HTTPException(status_code=409, detail="Não existe base sintética gerada. Rode scripts/gerar_base_sintetica.py.")
    sessao.base = dados.base
    db.commit()
    service.registrar_auditoria(db, "base_alterada", usuario=usuario, ip=ip_do_cliente(request), detalhe={"base": dados.base})
    return _me(usuario, sessao)


@router.post("/auth/mfa/reautenticar")
def mfa_reautenticar(
    dados: MfaCodigoIn, request: Request, sessao: Sessao = Depends(sessao_atual), db: Session = Depends(get_db)
):
    """Step-up: confirma o código do app de novo pra liberar ações críticas por alguns minutos."""
    usuario = sessao.usuario
    _limitar_mfa(usuario, request, db)
    try:
        service.reautenticar_mfa(db, sessao, dados.codigo, ip=ip_do_cliente(request))
    except service.ErroLogin:
        raise HTTPException(status_code=401, detail="Código inválido. Use o código novo do app (não pode repetir o último).")
    return {"ok": True, "valido_por_minutos": config.MFA_REAUTENTICAR_MIN}


@router.get("/auth/me", response_model=MeOut)
def eu(sessao: Sessao = Depends(sessao_atual)):
    return _me(sessao.usuario, sessao)


@router.post("/auth/logout")
def logout(request: Request, response: Response, sessao: Sessao = Depends(sessao_qualquer), db: Session = Depends(get_db)):
    usuario = sessao.usuario
    service.revogar_sessao(db, sessao)
    service.registrar_auditoria(db, "logout", usuario=usuario, ip=ip_do_cliente(request))
    response.delete_cookie(config.COOKIE_SESSAO, path="/")
    return {"ok": True}


@router.post("/auth/trocar-senha")
def trocar_senha(dados: TrocarSenhaIn, request: Request, sessao: Sessao = Depends(sessao_atual), db: Session = Depends(get_db)):
    usuario = sessao.usuario
    ip = ip_do_cliente(request)
    if not service.limitador_escrita_pesada.permitir(f"senha:{usuario.id}"):
        raise HTTPException(status_code=429, detail="Muitas tentativas. Aguarde um minuto.")
    try:
        service.trocar_senha(db, usuario, dados.senha_atual, dados.nova_senha, sessao_atual_id=sessao.id)
    except service.ErroNegocio as exc:
        service.registrar_auditoria(db, "senha_troca_falha", usuario=usuario, ip=ip, sucesso=False, detalhe={"motivo": exc.mensagem})
        raise _erro(exc)
    service.registrar_auditoria(db, "senha_trocada", usuario=usuario, ip=ip)
    return {"ok": True}


# --------------------------------------------------------------------------------------
# Administração de usuários
# --------------------------------------------------------------------------------------
@router.get("/usuarios", response_model=list[UsuarioOut])
def listar_usuarios(_: Usuario = Depends(exige(GERIR_USUARIOS)), db: Session = Depends(get_db)):
    return [_usuario_out(u) for u in db.query(Usuario).order_by(Usuario.username).all()]


@router.post("/usuarios", status_code=201)
def criar_usuario(
    dados: UsuarioCreate, request: Request, admin: Usuario = Depends(exige_recente(GERIR_USUARIOS)), db: Session = Depends(get_db)
):
    temporaria = service.gerar_senha_temporaria()
    try:
        usuario = service.criar_usuario(
            db, dados.username, dados.nome, dados.papel, temporaria,
            distrito_id=dados.distrito_id, troca_senha_obrigatoria=True,
        )
    except service.ErroNegocio as exc:
        raise _erro(exc)
    service.registrar_auditoria(
        db, "usuario_criado", usuario=admin, entidade="usuario", entidade_id=usuario.id, ip=ip_do_cliente(request),
        detalhe={"username": usuario.username, "papel": usuario.papel, "distrito_id": usuario.distrito_id},
    )
    # A senha temporária aparece SÓ aqui, uma vez. Não é guardada em claro em lugar nenhum.
    return {"usuario": _usuario_out(usuario), "senha_temporaria": temporaria}


def _alvo(db: Session, usuario_id: int) -> Usuario:
    alvo = db.get(Usuario, usuario_id)
    if alvo is None:
        raise HTTPException(status_code=404, detail="Usuário não encontrado.")
    return alvo


@router.patch("/usuarios/{usuario_id}", response_model=UsuarioOut)
def atualizar_usuario(
    usuario_id: int, dados: UsuarioUpdate, request: Request,
    admin: Usuario = Depends(exige_recente(GERIR_USUARIOS)), db: Session = Depends(get_db),
):
    alvo = _alvo(db, usuario_id)
    mudou_privilegio = False
    try:
        if alvo.id == admin.id and (
            (dados.papel is not None and dados.papel != alvo.papel) or dados.ativo is False
        ):
            raise service.ErroNegocio("Você não pode rebaixar nem desativar a própria conta.", status=409)
        service.garantir_que_resta_admin(db, alvo, novo_papel=dados.papel, novo_ativo=dados.ativo)

        novo_papel = dados.papel if dados.papel is not None else alvo.papel
        if novo_papel not in PAPEIS:
            raise service.ErroNegocio(f"Perfil inválido. Use um destes: {', '.join(PAPEIS)}.")
        novo_distrito = dados.distrito_id if "distrito_id" in dados.model_fields_set else alvo.distrito_id
        if novo_papel != "supervisor":
            novo_distrito = None  # restrição de distrito só faz sentido pra supervisor
        if novo_distrito is not None and db.get(coleta_models.Distrito, novo_distrito) is None:
            raise service.ErroNegocio("Distrito não encontrado.")

        if novo_papel != alvo.papel or novo_distrito != alvo.distrito_id:
            mudou_privilegio = True
        if dados.ativo is not None and dados.ativo != alvo.ativo:
            mudou_privilegio = True
            alvo.ativo = dados.ativo
        if dados.nome is not None:
            alvo.nome = dados.nome[:120]
        alvo.papel, alvo.distrito_id = novo_papel, novo_distrito
        db.commit()
    except service.ErroNegocio as exc:
        db.rollback()
        raise _erro(exc)

    if mudou_privilegio:
        service.revogar_sessoes_do_usuario(db, alvo.id)  # sessões antigas não carregam privilégio velho
    service.registrar_auditoria(
        db, "usuario_alterado", usuario=admin, entidade="usuario", entidade_id=alvo.id, ip=ip_do_cliente(request),
        detalhe={"campos": sorted(dados.model_fields_set), "papel": alvo.papel, "ativo": alvo.ativo, "distrito_id": alvo.distrito_id},
    )
    db.refresh(alvo)
    return _usuario_out(alvo)


@router.post("/usuarios/{usuario_id}/redefinir-senha")
def redefinir_senha(
    usuario_id: int, request: Request, admin: Usuario = Depends(exige_recente(GERIR_USUARIOS)), db: Session = Depends(get_db)
):
    alvo = _alvo(db, usuario_id)
    temporaria = service.redefinir_senha_por_admin(db, alvo)
    service.registrar_auditoria(
        db, "senha_redefinida", usuario=admin, entidade="usuario", entidade_id=alvo.id, ip=ip_do_cliente(request)
    )
    return {"senha_temporaria": temporaria}


@router.post("/usuarios/{usuario_id}/redefinir-mfa", response_model=UsuarioOut)
def redefinir_mfa(
    usuario_id: int, request: Request, admin: Usuario = Depends(exige_recente(GERIR_USUARIOS)), db: Session = Depends(get_db)
):
    """Pessoa perdeu o celular E os códigos de recuperação: apaga a 2ª etapa; ela cadastra de novo no próximo acesso."""
    alvo = _alvo(db, usuario_id)
    service.redefinir_mfa_por_admin(db, alvo)
    service.registrar_auditoria(
        db, "mfa_redefinida", usuario=admin, entidade="usuario", entidade_id=alvo.id, ip=ip_do_cliente(request)
    )
    db.refresh(alvo)
    return _usuario_out(alvo)


@router.post("/usuarios/{usuario_id}/desbloquear", response_model=UsuarioOut)
def desbloquear(
    usuario_id: int, request: Request, admin: Usuario = Depends(exige_recente(GERIR_USUARIOS)), db: Session = Depends(get_db)
):
    alvo = _alvo(db, usuario_id)
    alvo.falhas_login, alvo.bloqueado_ate = 0, None
    db.commit()
    service.registrar_auditoria(
        db, "usuario_desbloqueado", usuario=admin, entidade="usuario", entidade_id=alvo.id, ip=ip_do_cliente(request)
    )
    return _usuario_out(alvo)


# --------------------------------------------------------------------------------------
# Trilha de auditoria (somente leitura -- não existe rota pra editar nem apagar)
# --------------------------------------------------------------------------------------
@router.post("/auditoria/verificar-marca")
def verificar_marca(
    request: Request, arquivo: UploadFile = File(...),
    admin: Usuario = Depends(exige(VER_AUDITORIA)), db: Session = Depends(get_db),
):
    """Lê a marca d'água escondida num PNG exportado pelo sistema: diz quem exportou, quando e de qual base."""
    if not service.limitador_escrita_pesada.permitir(f"marca:{admin.id}"):
        raise HTTPException(status_code=429, detail="Muitas verificações seguidas. Aguarde um minuto.")
    conteudo = arquivo.file.read(config.UPLOAD_MAX_BYTES + 1)
    if len(conteudo) > config.UPLOAD_MAX_BYTES:
        raise HTTPException(status_code=413, detail="Arquivo grande demais.")
    dados = estego.ler_marca(conteudo)
    achou = None
    if dados:
        achou = db.query(Auditoria).filter(Auditoria.acao == "relatorio_exportado", Auditoria.entidade_id == str(dados.get("id", ""))[:40]).first() is not None
    service.registrar_auditoria(
        db, "marca_verificada", usuario=admin, ip=ip_do_cliente(request), sucesso=bool(dados),
        detalhe={"encontrada": bool(dados), "sha256": hashlib.sha256(conteudo).hexdigest()},
    )
    return {"encontrada": bool(dados), "dados": dados, "registrada_na_auditoria": achou}


@router.get("/auditoria/integridade")
def integridade_da_auditoria(_: Usuario = Depends(exige(VER_AUDITORIA)), db: Session = Depends(get_db)):
    """Confere a cadeia de HMAC da trilha: acusa a primeira linha editada ou removida."""
    return service.verificar_trilha(db)


@router.get("/auditoria", response_model=list[AuditoriaOut])
def listar_auditoria(
    limite: int = 100,
    deslocamento: int = 0,
    acao: str | None = None,
    username: str | None = None,
    _: Usuario = Depends(exige(VER_AUDITORIA)),
    db: Session = Depends(get_db),
):
    limite = max(1, min(limite, 500))
    q = db.query(Auditoria)
    if acao:
        q = q.filter(Auditoria.acao == acao[:40])
    if username:
        q = q.filter(Auditoria.username == username[:40])
    return q.order_by(Auditoria.id.desc()).offset(max(0, deslocamento)).limit(limite).all()
