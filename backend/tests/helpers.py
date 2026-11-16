"""Funções de apoio dos testes de API."""
from seguranca import service

SENHA = "Senha-Forte-123"


def criar_usuario(db, username="ana", papel="admin", senha=SENHA, distrito_id=None, troca=False):
    return service.criar_usuario(
        db, username, f"Pessoa {username}", papel, senha, distrito_id=distrito_id, troca_senha_obrigatoria=troca
    )


_SEGREDOS_MFA: dict[str, str] = {}  # username -> segredo TOTP (vive só durante os testes)


def _codigo_agora(username):
    """Código TOTP válido AGORA. Zera o anti-replay do usuário: o teste faz vários logins no mesmo
    passo de 30 s, e só o teste de replay (que não usa este helper) precisa dele ligado."""
    from seguranca import mfa
    from seguranca.models import Usuario
    from shared.database import SessionLocal

    s = SessionLocal()
    try:
        s.query(Usuario).filter_by(username=username).update({Usuario.mfa_ultimo_passo: 0})
        s.commit()
    finally:
        s.close()
    return mfa.codigo_totp(_SEGREDOS_MFA[username], mfa.passo_atual())


def login(cliente, username="ana", senha=SENHA):
    """Faz o login COMPLETO (senha + 2ª etapa, cadastrando o app no 1º acesso) e devolve o
    token CSRF da sessão completa (o cookie fica no `cliente`)."""
    r = cliente.post("/auth/login", json={"username": username, "senha": senha})
    assert r.status_code == 200, r.text
    corpo = r.json()
    csrf_pre = {"X-CSRF-Token": corpo["csrf_token"]}
    if corpo["mfa_etapa"] == "configurar":
        c = cliente.post("/auth/mfa/iniciar", headers=csrf_pre)
        assert c.status_code == 200, c.text
        _SEGREDOS_MFA[username] = c.json()["segredo"]
        r2 = cliente.post("/auth/mfa/confirmar", json={"codigo": _codigo_agora(username)}, headers=csrf_pre)
    else:
        r2 = cliente.post("/auth/mfa/verificar", json={"codigo": _codigo_agora(username)}, headers=csrf_pre)
    assert r2.status_code == 200, r2.text
    return r2.json()["csrf_token"]


def csrf(token):
    return {"X-CSRF-Token": token}


def entrar_como(cliente, db, papel, username=None, distrito_id=None):
    """Cria um usuário com o papel, loga e devolve (usuario, headers com CSRF)."""
    username = username or f"u_{papel}"
    usuario = criar_usuario(db, username, papel, distrito_id=distrito_id)
    token = login(cliente, username)
    return usuario, csrf(token)


class ModeloFalso:
    """Modelo de risco de mentira: sempre devolve o nível combinado. Deixa os testes de regra de
    negócio (alerta, dedupe, ciclo de cada bairro) independentes do treino de verdade."""

    def __init__(self, nivel="alto", prob_alto=0.9):
        self.nivel, self.prob_alto = nivel, prob_alto

    def prever(self, totais, mes):
        return self.nivel, self.prob_alto
