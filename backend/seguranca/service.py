"""Regras de segurança (sem HTTP aqui: quem fala HTTP é deps.py/router.py)."""
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
import unicodedata
from datetime import timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from sqlalchemy.orm import Session

from coleta import models as coleta_models
from seguranca import config, cripto, mfa
from seguranca.models import Auditoria, CodigoRecuperacao, EventoLimiteTaxa, Sessao, Usuario, agora_utc
from seguranca.permissoes import PAPEIS

# --------------------------------------------------------------------------------------
# Senhas
# --------------------------------------------------------------------------------------
_hasher = PasswordHasher(
    time_cost=config.ARGON2_TIME,
    memory_cost=config.ARGON2_MEM_KIB,
    parallelism=config.ARGON2_PARALELISMO,
)

_USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._@+-]{2,39}$")
_SENHAS_COMUNS = {
    "1234567890", "12345678910", "senha12345", "senha123456", "password123", "password1234",
    "qwertyuiop", "qwerty12345", "abc1234567", "ovitrampas", "ovitrampas1", "ovitrampas123",
    "brasil12345", "recife12345", "mudar12345", "trocar12345", "admin12345", "administrador",
}
_ALFABETO_TEMP = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # sem 0/O/1/l/I


def gerar_hash(senha: str) -> str:
    return _hasher.hash(senha)


def verificar_senha(senha_hash: str, senha: str) -> bool:
    try:
        return _hasher.verify(senha_hash, senha)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


# Hash de uma senha qualquer, usado pra gastar o MESMO tempo quando o usuário não existe:
# sem isso, "usuário inexistente" responde bem mais rápido e vira oráculo de enumeração.
_HASH_FALSO = gerar_hash("senha-falsa-pra-igualar-o-tempo")


def validar_senha(senha: str, username: str = "") -> str | None:
    """Política de senha (NIST SP 800-63B: comprimento > composição). Devolve o
    motivo da recusa em português, ou None se está ok."""
    if len(senha) < config.SENHA_MIN:
        return f"A senha precisa ter pelo menos {config.SENHA_MIN} caracteres."
    if len(senha) > config.SENHA_MAX:
        return f"A senha pode ter no máximo {config.SENHA_MAX} caracteres."
    if senha.lower() in _SENHAS_COMUNS:
        return "Essa senha é muito comum. Escolha outra."
    if username and username.lower() in senha.lower():
        return "A senha não pode conter o nome de usuário."
    if senha.isdigit():
        return "A senha não pode ser só números."
    if len(set(senha)) < 5:
        return "A senha é repetitiva demais."
    return None


def gerar_senha_temporaria() -> str:
    """Senha aleatória (CSPRNG) que sempre passa na política. Exibida UMA vez pro admin."""
    while True:
        s = "".join(secrets.choice(_ALFABETO_TEMP) for _ in range(16))
        if any(c.islower() for c in s) and any(c.isupper() for c in s) and any(c.isdigit() for c in s):
            return s


# --------------------------------------------------------------------------------------
# Limitador de taxa PERSISTENTE (janela deslizante guardada no banco)
# --------------------------------------------------------------------------------------
_relogio = time.time  # epoch: precisa ser comparável entre processos e reinícios


class LimitadorTaxa:
    """Cada tentativa vira uma linha em `limite_taxa_eventos`. Como o estado está no banco,
    reiniciar o servidor não zera o limite e vários processos compartilham a mesma contagem.
    Usa uma sessão própria e curta (a da requisição pode estar no meio de outra transação)."""

    def __init__(self, nome: str, maximo: int, janela_s: float):
        self.nome = nome
        self.maximo = maximo
        self.janela_s = janela_s
        self._lock = threading.Lock()  # serializa contagem+inserção dentro do processo

    def _chave(self, chave: str) -> str:
        return f"{self.nome}:{chave}"[:80]

    def permitir(self, chave: str) -> bool:
        from shared.database import SessionLocal

        chave = self._chave(chave)
        agora = _relogio()
        with self._lock:
            sessao = SessionLocal()
            try:
                sessao.query(EventoLimiteTaxa).filter(
                    EventoLimiteTaxa.chave == chave, EventoLimiteTaxa.instante < agora - self.janela_s
                ).delete()
                recentes = sessao.query(EventoLimiteTaxa).filter(EventoLimiteTaxa.chave == chave).count()
                if recentes >= self.maximo:
                    sessao.commit()
                    return False
                sessao.add(EventoLimiteTaxa(chave=chave, instante=agora))
                sessao.commit()
                return True
            finally:
                sessao.close()

    def zerar(self) -> None:
        from shared.database import SessionLocal

        with self._lock:
            sessao = SessionLocal()
            try:
                sessao.query(EventoLimiteTaxa).filter(EventoLimiteTaxa.chave.like(f"{self.nome}:%")).delete(synchronize_session=False)
                sessao.commit()
            finally:
                sessao.close()


limitador_login_ip = LimitadorTaxa("login", config.LOGIN_IP_MAX, config.LOGIN_IP_JANELA_S)
limitador_escrita_pesada = LimitadorTaxa("escrita", config.ESCRITA_PESADA_POR_MIN, 60)
limitador_mfa = LimitadorTaxa("mfa", config.MFA_TENTATIVAS_IP_MAX, config.MFA_TENTATIVAS_JANELA_S)


# --------------------------------------------------------------------------------------
# Auditoria
# --------------------------------------------------------------------------------------
_CHAVES_SENSIVEIS = {"senha", "password", "senha_atual", "nova_senha", "senha_temporaria", "token", "csrf_token", "hash"}
_CONTROLE_RE = re.compile(r"[\x00-\x1f\x7f]")


def _limpar_texto(valor, limite: int) -> str | None:
    if valor is None:
        return None
    return _CONTROLE_RE.sub("", str(valor))[:limite]


def _limpar_detalhe(detalhe: dict | None) -> str | None:
    if not detalhe:
        return None
    seguro = {k: ("***" if k.lower() in _CHAVES_SENSIVEIS else v) for k, v in detalhe.items()}
    return json.dumps(seguro, ensure_ascii=False, default=str)[:2000]


def registrar_auditoria(
    db: Session,
    acao: str,
    *,
    usuario: Usuario | None = None,
    username: str | None = None,
    entidade: str | None = None,
    entidade_id=None,
    detalhe: dict | None = None,
    ip: str | None = None,
    sucesso: bool = True,
) -> None:
    """Grava e COMMITA na hora (a trilha não pode depender do resto da transação).
    Chame depois de terminar o trabalho principal da requisição."""
    from shared.database import SessionLocal

    linha = Auditoria(
        em=agora_utc(),
        usuario_id=usuario.id if usuario else None,
        username=_limpar_texto(usuario.username if usuario else username, 40),
        acao=acao,
        entidade=entidade,
        entidade_id=_limpar_texto(entidade_id, 40),
        detalhe=_limpar_detalhe(detalhe),
        ip=_limpar_texto(ip, 45),
        sucesso=sucesso,
    )
    db.commit()  # confirma o trabalho principal que a rota já fez nesta sessão
    # A trilha vai SEMPRE pro banco real, mesmo quando a rota trabalhou na base sintética: assim
    # tudo que alguém fez (inclusive lá) fica registrado num lugar só, que a base de teste não apaga.
    auditoria_db = SessionLocal()
    try:
        with _trava_auditoria:  # a cadeia é sequencial: uma gravação por vez dentro do processo
            ultimo = (
                auditoria_db.query(Auditoria.hash_registro)
                .filter(Auditoria.hash_registro.isnot(None))
                .order_by(Auditoria.id.desc())
                .first()
            )
            linha.hash_anterior = ultimo[0] if ultimo else HASH_INICIAL
            linha.hash_registro = _hash_da_linha(linha.hash_anterior, linha, cripto.subchave("auditoria"))
            auditoria_db.add(linha)
            auditoria_db.commit()
    finally:
        auditoria_db.close()


# --------------------------------------------------------------------------------------
# Integridade da trilha de auditoria (cadeia de HMAC)
# --------------------------------------------------------------------------------------
HASH_INICIAL = "0" * 64
_trava_auditoria = threading.Lock()


def _hash_da_linha(anterior: str, linha: Auditoria, chave: bytes) -> str:
    """HMAC-SHA256 de (hash da linha anterior + conteúdo desta). Sem a chave não dá pra refazer a cadeia
    depois de editar uma linha; com ela, qualquer edição/remoção muda o hash e a verificação acusa."""
    conteudo = "\x1f".join(
        str(x if x is not None else "")
        for x in (
            linha.em.isoformat(), linha.usuario_id, linha.username, linha.acao, linha.entidade,
            linha.entidade_id, linha.detalhe, linha.ip, int(bool(linha.sucesso)),
        )
    )
    return hmac.new(chave, f"{anterior}|{conteudo}".encode(), hashlib.sha256).hexdigest()


def verificar_trilha(db: Session) -> dict:
    """Confere a cadeia inteira. `ok=False` aponta a primeira linha onde ela quebra e por quê.

    Limites (honestos): apagar as ÚLTIMAS linhas não quebra a cadeia (guarde `ultimo_hash`/`ultimo_id`
    fora do servidor para detectar isso); e quem tem a chave-mestra consegue refazer a cadeia."""
    chaves = cripto.subchaves("auditoria")
    linhas = db.query(Auditoria).filter(Auditoria.hash_registro.isnot(None)).order_by(Auditoria.id).all()
    sem_hash = db.query(Auditoria).filter(Auditoria.hash_registro.is_(None)).count()
    quebra, anterior = None, None
    for linha in linhas:
        if anterior is None and linha.hash_anterior != HASH_INICIAL:
            quebra = {"id": linha.id, "motivo": "A cadeia não começa do início: registros do começo foram removidos."}
        elif anterior is not None and linha.hash_anterior != anterior:
            quebra = {"id": linha.id, "motivo": "Falta um registro antes deste (linha removida ou inserida no meio da trilha)."}
        elif not any(hmac.compare_digest(_hash_da_linha(linha.hash_anterior, linha, k), linha.hash_registro) for k in chaves):
            quebra = {"id": linha.id, "motivo": "O conteúdo deste registro foi alterado depois de gravado."}
        if quebra:
            break
        anterior = linha.hash_registro
    return {
        "ok": quebra is None,
        "registros_na_cadeia": len(linhas),
        "registros_anteriores_a_cadeia": sem_hash,
        "ultimo_id": linhas[-1].id if linhas else None,
        "ultimo_hash": linhas[-1].hash_registro if linhas else None,
        "quebra": quebra,
    }


# --------------------------------------------------------------------------------------
# Usuários
# --------------------------------------------------------------------------------------
class ErroNegocio(Exception):
    """Violação de regra (vira 4xx na rota, com a mensagem pro usuário)."""

    def __init__(self, mensagem: str, status: int = 422):
        super().__init__(mensagem)
        self.mensagem = mensagem
        self.status = status


def normalizar_username(username: str) -> str:
    return unicodedata.normalize("NFKC", username or "").strip().lower()


def criar_usuario(
    db: Session,
    username: str,
    nome: str,
    papel: str,
    senha: str,
    *,
    distrito_id: int | None = None,
    troca_senha_obrigatoria: bool = False,
) -> Usuario:
    username = normalizar_username(username)
    if not _USERNAME_RE.match(username):
        raise ErroNegocio("Usuário inválido: use 3 a 40 caracteres (letras minúsculas, números, '.', '_' ou '-').")
    nome = _limpar_texto((nome or "").strip(), 120) or ""
    if not nome:
        raise ErroNegocio("Informe o nome da pessoa.")
    if papel not in PAPEIS:
        raise ErroNegocio(f"Perfil inválido. Use um destes: {', '.join(PAPEIS)}.")
    if distrito_id is not None:
        if papel != "supervisor":
            raise ErroNegocio("Só o perfil 'supervisor' pode ser restrito a um distrito.")
        if db.get(coleta_models.Distrito, distrito_id) is None:
            raise ErroNegocio("Distrito não encontrado.")
    motivo = validar_senha(senha, username)
    if motivo:
        raise ErroNegocio(motivo)
    if db.query(Usuario).filter_by(username=username).first():
        raise ErroNegocio("Esse nome de usuário já existe.", status=409)

    usuario = Usuario(
        username=username,
        nome=nome,
        senha_hash=gerar_hash(senha),
        papel=papel,
        distrito_id=distrito_id,
        troca_senha_obrigatoria=troca_senha_obrigatoria,
    )
    db.add(usuario)
    db.commit()
    db.refresh(usuario)
    return usuario


def _admins_ativos(db: Session) -> int:
    return db.query(Usuario).filter_by(papel="admin", ativo=True).count()


def garantir_que_resta_admin(db: Session, usuario: Usuario, *, novo_papel: str | None, novo_ativo: bool | None) -> None:
    """Impede deixar o sistema sem nenhum administrador ativo."""
    perde_admin = usuario.papel == "admin" and usuario.ativo and (
        (novo_papel is not None and novo_papel != "admin") or (novo_ativo is False)
    )
    if perde_admin and _admins_ativos(db) <= 1:
        raise ErroNegocio("Não dá: este é o único administrador ativo.", status=409)


# --------------------------------------------------------------------------------------
# Login e sessões
# --------------------------------------------------------------------------------------
class ErroLogin(Exception):
    """Sempre a MESMA mensagem pro usuário (não revela se o login existe, se está
    bloqueado ou se a senha estava quase certa)."""


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def autenticar(db: Session, username: str, senha: str, *, ip: str | None, user_agent: str | None) -> tuple[Usuario, str, Sessao]:
    """Confere credenciais. Devolve (usuario, token_do_cookie, sessao) ou levanta ErroLogin."""
    username_n = normalizar_username(username)[:40]
    usuario = db.query(Usuario).filter_by(username=username_n).first() if _USERNAME_RE.match(username_n) else None
    agora = agora_utc()

    if usuario is None or not usuario.ativo:
        verificar_senha(_HASH_FALSO, senha)  # igualar o tempo de resposta
        registrar_auditoria(db, "login_falha", username=username_n, ip=ip, sucesso=False, detalhe={"motivo": "usuario_invalido"})
        raise ErroLogin()

    if usuario.bloqueado_ate and usuario.bloqueado_ate > agora:
        registrar_auditoria(db, "login_bloqueado", usuario=usuario, ip=ip, sucesso=False)
        raise ErroLogin()

    if not verificar_senha(usuario.senha_hash, senha):
        usuario.falhas_login = (usuario.falhas_login or 0) + 1
        bloqueou = usuario.falhas_login >= config.LOGIN_MAX_FALHAS
        if bloqueou:
            usuario.bloqueado_ate = agora + timedelta(minutes=config.LOGIN_BLOQUEIO_MIN)
            usuario.falhas_login = 0
        db.commit()
        registrar_auditoria(db, "login_falha", usuario=usuario, ip=ip, sucesso=False, detalhe={"motivo": "senha_incorreta"})
        if bloqueou:
            registrar_auditoria(
                db, "conta_bloqueada", usuario=usuario, ip=ip, sucesso=False,
                detalhe={"minutos": config.LOGIN_BLOQUEIO_MIN},
            )
        raise ErroLogin()

    # Sucesso. Se os parâmetros do Argon2 mudaram desde que o hash foi criado, atualiza.
    if _hasher.check_needs_rehash(usuario.senha_hash):
        usuario.senha_hash = gerar_hash(senha)
    # Senha certa NÃO zera o contador de falhas: ele só zera quando a 2ª etapa também passa.
    # (Senão quem sabe a senha poderia chutar códigos sem limite, refazendo o login a cada 5.)
    # Aqui nasce só uma PRÉ-SESSÃO (mfa_ok=False, vida curta): sozinha ela não abre nenhuma rota de dado.
    token, sessao = criar_sessao(db, usuario, ip=ip, user_agent=user_agent, mfa_ok=False)
    db.commit()
    registrar_auditoria(db, "login_senha_ok", usuario=usuario, ip=ip, detalhe={"mfa": "verificar" if usuario.mfa_ativo else "configurar"})
    return usuario, token, sessao


def criar_sessao(db: Session, usuario: Usuario, *, ip: str | None, user_agent: str | None, mfa_ok: bool = True) -> tuple[str, Sessao]:
    agora = agora_utc()
    # faxina barata de sessões vencidas há mais de um dia
    db.query(Sessao).filter(Sessao.expira_em < agora - timedelta(days=1)).delete()
    token = secrets.token_urlsafe(32)  # 256 bits
    vida = timedelta(minutes=config.MFA_PRE_SESSAO_MIN) if not mfa_ok else timedelta(hours=config.SESSAO_MAX_HORAS)
    sessao = Sessao(
        id=_hash_token(token),
        usuario_id=usuario.id,
        csrf_token=secrets.token_urlsafe(32),
        criado_em=agora,
        ultimo_uso_em=agora,
        expira_em=agora + vida,
        ip=_limpar_texto(ip, 45),
        user_agent=_limpar_texto(user_agent, 200),
        mfa_ok=mfa_ok,
        mfa_confirmado_em=agora if mfa_ok else None,
    )
    db.add(sessao)
    db.commit()
    db.refresh(sessao)
    return token, sessao


def validar_sessao(db: Session, token: str | None) -> Sessao | None:
    if not token or len(token) > 200:
        return None
    sessao = db.get(Sessao, _hash_token(token))
    if sessao is None or sessao.revogada:
        return None
    agora = agora_utc()
    usuario = sessao.usuario
    vencida = agora >= sessao.expira_em or (agora - sessao.ultimo_uso_em) > timedelta(minutes=config.SESSAO_OCIOSA_MIN)
    if vencida or usuario is None or not usuario.ativo:
        sessao.revogada = True
        db.commit()
        return None
    # renova o "último uso" no máximo 1x por minuto (evita escrita no banco a cada request)
    if (agora - sessao.ultimo_uso_em) > timedelta(seconds=60):
        sessao.ultimo_uso_em = agora
        db.commit()
    return sessao


def revogar_sessao(db: Session, sessao: Sessao) -> None:
    sessao.revogada = True
    db.commit()


def revogar_sessoes_do_usuario(db: Session, usuario_id: int, *, exceto_id: str | None = None) -> None:
    q = db.query(Sessao).filter(Sessao.usuario_id == usuario_id, Sessao.revogada.is_(False))
    if exceto_id:
        q = q.filter(Sessao.id != exceto_id)
    q.update({Sessao.revogada: True})
    db.commit()


def trocar_senha(db: Session, usuario: Usuario, senha_atual: str, nova_senha: str, *, sessao_atual_id: str | None) -> None:
    if not verificar_senha(usuario.senha_hash, senha_atual):
        raise ErroNegocio("A senha atual está incorreta.", status=403)
    if verificar_senha(usuario.senha_hash, nova_senha):
        raise ErroNegocio("A nova senha precisa ser diferente da atual.")
    motivo = validar_senha(nova_senha, usuario.username)
    if motivo:
        raise ErroNegocio(motivo)
    usuario.senha_hash = gerar_hash(nova_senha)
    usuario.troca_senha_obrigatoria = False
    db.commit()
    # quem tinha a senha antiga (e uma sessão aberta) perde o acesso
    revogar_sessoes_do_usuario(db, usuario.id, exceto_id=sessao_atual_id)


# --------------------------------------------------------------------------------------
# Verificação em duas etapas (obrigatória pra todos)
# --------------------------------------------------------------------------------------
def _registrar_falha_mfa(db: Session, usuario: Usuario, ip: str | None, motivo: str) -> None:
    """Código errado conta no MESMO contador da senha errada: 5 falhas seguidas bloqueiam a conta."""
    usuario.falhas_login = (usuario.falhas_login or 0) + 1
    bloqueou = usuario.falhas_login >= config.LOGIN_MAX_FALHAS
    if bloqueou:
        usuario.bloqueado_ate = agora_utc() + timedelta(minutes=config.LOGIN_BLOQUEIO_MIN)
        usuario.falhas_login = 0
    db.commit()
    registrar_auditoria(db, "mfa_falha", usuario=usuario, ip=ip, sucesso=False, detalhe={"motivo": motivo})
    if bloqueou:
        revogar_sessoes_do_usuario(db, usuario.id)
        registrar_auditoria(db, "conta_bloqueada", usuario=usuario, ip=ip, sucesso=False, detalhe={"minutos": config.LOGIN_BLOQUEIO_MIN})


def _bloqueado(usuario: Usuario) -> bool:
    return bool(usuario.bloqueado_ate and usuario.bloqueado_ate > agora_utc())


def iniciar_mfa(db: Session, usuario: Usuario) -> dict:
    """Começa (ou recomeça) o cadastro: gera um segredo novo e o devolve UMA vez, pra virar QR code."""
    if usuario.mfa_ativo:
        raise ErroNegocio("A verificação em duas etapas já está configurada nesta conta.", status=409)
    segredo = mfa.gerar_segredo()
    usuario.mfa_segredo = mfa.cifrar(segredo)
    usuario.mfa_ultimo_passo = 0
    db.commit()
    uri = mfa.uri_otpauth(segredo, usuario.username)
    return {"segredo": segredo, "uri": uri, "qr": mfa.matriz_qr(uri)}


def _gravar_codigos_recuperacao(db: Session, usuario: Usuario) -> list[str]:
    db.query(CodigoRecuperacao).filter_by(usuario_id=usuario.id).delete()
    codigos = mfa.gerar_codigos_recuperacao()
    for c in codigos:
        db.add(CodigoRecuperacao(usuario_id=usuario.id, codigo_hash=mfa.hash_codigo_recuperacao(c)))
    db.commit()
    return codigos


def confirmar_mfa(db: Session, usuario: Usuario, codigo: str, *, ip: str | None) -> list[str]:
    """Fecha o cadastro: o código do app prova que a pessoa realmente escaneou o QR."""
    if usuario.mfa_ativo:
        raise ErroNegocio("A verificação em duas etapas já está configurada nesta conta.", status=409)
    if _bloqueado(usuario):
        raise ErroLogin()
    segredo = mfa.decifrar(usuario.mfa_segredo) if usuario.mfa_segredo else None
    if segredo is None:
        raise ErroNegocio("Comece o cadastro de novo: gere um novo QR code.", status=409)
    passo = mfa.verificar_totp(segredo, codigo, usuario.mfa_ultimo_passo or 0)
    if passo is None:
        _registrar_falha_mfa(db, usuario, ip, "codigo_cadastro_incorreto")
        raise ErroLogin()
    usuario.mfa_ativo = True
    usuario.mfa_ultimo_passo = passo
    db.commit()
    codigos = _gravar_codigos_recuperacao(db, usuario)
    registrar_auditoria(db, "mfa_ativada", usuario=usuario, ip=ip)
    return codigos


def verificar_mfa(db: Session, usuario: Usuario, codigo: str, *, ip: str | None) -> None:
    """2ª etapa do login: código do app (6 dígitos) OU um código de recuperação (uso único)."""
    if _bloqueado(usuario):
        raise ErroLogin()
    segredo = mfa.decifrar(usuario.mfa_segredo) if usuario.mfa_segredo else None
    if segredo is None:
        raise ErroLogin()

    if mfa.parece_codigo_recuperacao(codigo):
        achado = (
            db.query(CodigoRecuperacao)
            .filter_by(usuario_id=usuario.id, codigo_hash=mfa.hash_codigo_recuperacao(codigo))
            .filter(CodigoRecuperacao.usado_em.is_(None))
            .first()
        )
        if achado is None:
            _registrar_falha_mfa(db, usuario, ip, "recuperacao_incorreto")
            raise ErroLogin()
        achado.usado_em = agora_utc()
        db.commit()
        restantes = db.query(CodigoRecuperacao).filter_by(usuario_id=usuario.id).filter(CodigoRecuperacao.usado_em.is_(None)).count()
        registrar_auditoria(db, "mfa_codigo_recuperacao_usado", usuario=usuario, ip=ip, detalhe={"restantes": restantes})
        return

    passo = mfa.verificar_totp(segredo, codigo, usuario.mfa_ultimo_passo or 0)
    if passo is None:
        _registrar_falha_mfa(db, usuario, ip, "codigo_incorreto")
        raise ErroLogin()
    usuario.mfa_ultimo_passo = passo
    db.commit()


def promover_sessao(db: Session, pre: Sessao, usuario: Usuario, *, ip: str | None, user_agent: str | None) -> tuple[str, Sessao]:
    """2ª etapa concluída: troca a pré-sessão por uma sessão completa NOVA (token novo -- o da
    pré-sessão não vale mais, o que fecha a porta pra fixação de sessão)."""
    revogar_sessao(db, pre)
    usuario.falhas_login = 0
    usuario.bloqueado_ate = None
    usuario.ultimo_login_em = agora_utc()
    token, sessao = criar_sessao(db, usuario, ip=ip, user_agent=user_agent, mfa_ok=True)
    registrar_auditoria(db, "login", usuario=usuario, ip=ip)
    return token, sessao


def reautenticar_mfa(db: Session, sessao: Sessao, codigo: str, *, ip: str | None) -> None:
    """Step-up: prova o 2º fator de novo (só código do app, não o de recuperação) pra liberar ações críticas."""
    usuario = sessao.usuario
    if _bloqueado(usuario):
        raise ErroLogin()
    segredo = mfa.decifrar(usuario.mfa_segredo) if usuario.mfa_segredo else None
    passo = mfa.verificar_totp(segredo, codigo, usuario.mfa_ultimo_passo or 0) if segredo else None
    if passo is None:
        _registrar_falha_mfa(db, usuario, ip, "reautenticacao_incorreta")
        raise ErroLogin()
    usuario.mfa_ultimo_passo = passo
    sessao.mfa_confirmado_em = agora_utc()
    db.commit()
    registrar_auditoria(db, "mfa_reautenticado", usuario=usuario, ip=ip)


def gerar_novos_codigos(db: Session, usuario: Usuario, codigo_totp: str, *, ip: str | None) -> list[str]:
    """Troca os códigos de recuperação (os antigos deixam de valer). Exige um código do app AGORA."""
    segredo = mfa.decifrar(usuario.mfa_segredo) if usuario.mfa_segredo else None
    passo = mfa.verificar_totp(segredo, codigo_totp, usuario.mfa_ultimo_passo or 0) if segredo and usuario.mfa_ativo else None
    if passo is None:
        raise ErroNegocio("Código do aplicativo incorreto.", status=403)
    usuario.mfa_ultimo_passo = passo
    db.commit()
    codigos = _gravar_codigos_recuperacao(db, usuario)
    registrar_auditoria(db, "mfa_codigos_regerados", usuario=usuario, ip=ip)
    return codigos


def redefinir_mfa_por_admin(db: Session, usuario: Usuario) -> None:
    """Perdeu o celular e os códigos de recuperação: apaga a 2ª etapa. No próximo acesso a pessoa
    cadastra de novo. Derruba todas as sessões dela."""
    usuario.mfa_ativo = False
    usuario.mfa_segredo = None
    usuario.mfa_ultimo_passo = 0
    db.query(CodigoRecuperacao).filter_by(usuario_id=usuario.id).delete()
    db.commit()
    revogar_sessoes_do_usuario(db, usuario.id)


def redefinir_senha_por_admin(db: Session, usuario: Usuario) -> str:
    """Gera senha temporária nova, exige troca no próximo acesso e derruba as sessões."""
    temporaria = gerar_senha_temporaria()
    usuario.senha_hash = gerar_hash(temporaria)
    usuario.troca_senha_obrigatoria = True
    usuario.falhas_login = 0
    usuario.bloqueado_ate = None
    db.commit()
    revogar_sessoes_do_usuario(db, usuario.id)
    return temporaria
