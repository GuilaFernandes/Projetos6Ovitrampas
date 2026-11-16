"""Tabelas de segurança. São ADICIONADAS ao mesmo banco de sempre (`create_all` só cria o
que falta) -- nada nas tabelas de coleta/previsão foi alterado."""
from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import relationship

from seguranca.cripto import TextoCifrado
from shared.database import Base


def agora_utc() -> datetime:
    """Tudo em UTC e sem tzinfo (SQLite não guarda fuso) -- uma convenção só no sistema inteiro."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Usuario(Base):
    __tablename__ = "usuarios"

    id = Column(Integer, primary_key=True)
    username = Column(String(40), unique=True, nullable=False, index=True)
    nome = Column(TextoCifrado, nullable=False)  # dado pessoal: cifrado no banco (cripto.TextoCifrado)
    # Argon2id (já inclui sal e parâmetros). NUNCA a senha em si.
    senha_hash = Column(String(255), nullable=False)
    papel = Column(String(20), nullable=False)
    # Supervisor de um distrito só enxerga/gerencia alertas dele. Nulo = sem restrição.
    distrito_id = Column(Integer, ForeignKey("distritos.id"), nullable=True)
    ativo = Column(Boolean, nullable=False, default=True)
    # Senha temporária (criada/redefinida por admin): bloqueia tudo até a pessoa trocar.
    troca_senha_obrigatoria = Column(Boolean, nullable=False, default=False)
    falhas_login = Column(Integer, nullable=False, default=0)
    bloqueado_ate = Column(DateTime, nullable=True)
    criado_em = Column(DateTime, nullable=False, default=agora_utc)
    ultimo_login_em = Column(DateTime, nullable=True)
    # Verificação em duas etapas (TOTP, RFC 6238). O segredo fica CIFRADO (Fernet); enquanto
    # `mfa_ativo` for falso ele é só o segredo "pendente" de um cadastro ainda não confirmado.
    mfa_ativo = Column(Boolean, nullable=False, default=False)
    mfa_segredo = Column(Text, nullable=True)
    mfa_ultimo_passo = Column(Integer, nullable=False, default=0)  # anti-replay: um código vale uma vez só


class CodigoRecuperacao(Base):
    """Códigos de uso único pra quem perdeu o celular. Só o hash é guardado."""

    __tablename__ = "codigos_recuperacao"

    id = Column(Integer, primary_key=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id"), nullable=False, index=True)
    codigo_hash = Column(String(64), nullable=False, index=True)
    usado_em = Column(DateTime, nullable=True)


class EventoLimiteTaxa(Base):
    """Uma linha por tentativa recente (login, escrita pesada...). Fica no banco -- e não na
    memória do processo -- pra o limite sobreviver a reinício e valer com vários processos."""

    __tablename__ = "limite_taxa_eventos"

    id = Column(Integer, primary_key=True)
    chave = Column(String(80), nullable=False, index=True)
    instante = Column(Float, nullable=False)  # epoch em segundos


class Sessao(Base):
    """Sessão no servidor (não JWT): dá pra revogar na hora (logout, usuário desativado,
    troca de senha). O cookie leva um token aleatório; aqui guardamos só o SHA-256 dele,
    então um vazamento do banco não entrega sessões utilizáveis."""

    __tablename__ = "sessoes"

    id = Column(String(64), primary_key=True)  # sha256(token) em hex
    usuario_id = Column(Integer, ForeignKey("usuarios.id"), nullable=False, index=True)
    csrf_token = Column(String(64), nullable=False)
    criado_em = Column(DateTime, nullable=False, default=agora_utc)
    ultimo_uso_em = Column(DateTime, nullable=False, default=agora_utc)
    expira_em = Column(DateTime, nullable=False)  # limite absoluto
    ip = Column(TextoCifrado, nullable=True)  # dado pessoal: cifrado no banco
    user_agent = Column(TextoCifrado, nullable=True)
    revogada = Column(Boolean, nullable=False, default=False)
    # Falso = só a senha foi conferida (pré-sessão, vida curta): falta a 2ª etapa.
    mfa_ok = Column(Boolean, nullable=False, default=False)
    # Base de dados que esta sessão enxerga: "real" (padrão) ou "sintetica" (só admin alterna).
    base = Column(String(12), nullable=False, default="real")
    # Última vez que a pessoa provou o 2º fator NESTA sessão: ações críticas exigem isso recente (step-up).
    mfa_confirmado_em = Column(DateTime, nullable=True)

    usuario = relationship("Usuario")


class Auditoria(Base):
    """Trilha append-only: quem fez o quê, quando e de onde. Nunca guarda senha, token
    nem o conteúdo de arquivos -- só metadados (ISO 27001 A.8.15 / LGPD art. 37)."""

    __tablename__ = "auditoria"

    id = Column(Integer, primary_key=True)
    em = Column(DateTime, nullable=False, default=agora_utc, index=True)
    usuario_id = Column(Integer, nullable=True)  # sem FK: o log sobrevive a um usuário apagado
    username = Column(String(40), nullable=True)  # cópia (login falho de usuário inexistente também é registrado)
    acao = Column(String(40), nullable=False, index=True)
    entidade = Column(String(40), nullable=True)
    entidade_id = Column(String(40), nullable=True)
    detalhe = Column(Text, nullable=True)  # JSON curto
    ip = Column(TextoCifrado, nullable=True)  # dado pessoal: cifrado no banco
    sucesso = Column(Boolean, nullable=False, default=True)
    # Cadeia de integridade (HMAC-SHA256): cada linha amarra a anterior. Editar ou apagar uma linha do
    # meio quebra a cadeia e a verificação aponta onde. Linhas antigas (sem hash) ficam fora da cadeia.
    hash_anterior = Column(String(64), nullable=True)
    hash_registro = Column(String(64), nullable=True, index=True)

