"""Parâmetros de segurança, todos sobrescrevíveis por variável de ambiente.

Os padrões são os restritivos (secure by default): nada aqui precisa ser ligado pra
ficar seguro, só desligado/afrouxado de propósito (ex.: Swagger em desenvolvimento).
Lidos uma vez, na importação do módulo -- reiniciar o servidor pra aplicar mudança.
"""
import os


def _bool(nome: str, padrao: bool = False) -> bool:
    return os.getenv(nome, "1" if padrao else "0").strip().lower() in ("1", "true", "sim", "yes")


def _int(nome: str, padrao: int) -> int:
    try:
        return int(os.getenv(nome, str(padrao)))
    except ValueError:
        return padrao


# --- transporte / exposição -------------------------------------------------------
# Ligue quando o sistema estiver atrás de HTTPS (proxy reverso): marca o cookie de
# sessão como Secure e envia HSTS. Em http://localhost de desenvolvimento fica desligado.
HTTPS = _bool("OVITRAMPAS_HTTPS")
# Só confie em X-Forwarded-For se houver um proxy NOSSO na frente (senão o cliente forja o IP).
CONFIAR_PROXY = _bool("OVITRAMPAS_TRUST_PROXY")
# Swagger/OpenAPI expõem o mapa da API: desligados por padrão.
DOCS_ATIVAS = _bool("OVITRAMPAS_DOCS")

# --- sessão ----------------------------------------------------------------------
COOKIE_SESSAO = "ovt_session"
SESSAO_OCIOSA_MIN = _int("OVITRAMPAS_SESSAO_OCIOSA_MIN", 30)  # sem atividade
SESSAO_MAX_HORAS = _int("OVITRAMPAS_SESSAO_MAX_HORAS", 8)  # vida máxima absoluta
CABECALHO_CSRF = "X-CSRF-Token"

# --- login: força bruta ----------------------------------------------------------
LOGIN_MAX_FALHAS = _int("OVITRAMPAS_LOGIN_MAX_FALHAS", 5)  # por conta, consecutivas
LOGIN_BLOQUEIO_MIN = _int("OVITRAMPAS_LOGIN_BLOQUEIO_MIN", 15)
LOGIN_IP_MAX = _int("OVITRAMPAS_LOGIN_IP_MAX", 10)  # tentativas por IP na janela
LOGIN_IP_JANELA_S = _int("OVITRAMPAS_LOGIN_IP_JANELA_S", 300)

# --- verificação em duas etapas (obrigatória pra TODOS os usuários) ---------------
MFA_EMISSOR = "Ovitrampas Recife"  # nome que aparece no app autenticador
MFA_PRE_SESSAO_MIN = _int("OVITRAMPAS_MFA_PRE_SESSAO_MIN", 10)  # prazo pra concluir a 2ª etapa depois da senha
MFA_TENTATIVAS_IP_MAX = _int("OVITRAMPAS_MFA_TENTATIVAS_MAX", 10)  # códigos por usuário na janela abaixo
MFA_TENTATIVAS_JANELA_S = 300
MFA_QTD_CODIGOS_RECUPERACAO = 8
# Ações críticas (gerir usuários) exigem o 2º fator confirmado há no máximo estes minutos (step-up).
MFA_REAUTENTICAR_MIN = _int("OVITRAMPAS_MFA_REAUTENTICAR_MIN", 10)
# Chave que cifra os segredos TOTP no banco. Em produção, defina OVITRAMPAS_MFA_KEY (gerada com
# `python -m seguranca.mfa --gerar-chave`); sem ela o sistema cria o arquivo abaixo (fora do git).
MFA_CHAVE_ENV = os.getenv("OVITRAMPAS_MFA_KEY", "").strip()
MFA_ARQUIVO_CHAVE = os.getenv("OVITRAMPAS_MFA_KEY_FILE", os.path.join(os.path.dirname(os.path.dirname(__file__)), "segredos", "mfa.key"))

# --- senha -----------------------------------------------------------------------
SENHA_MIN = 10
SENHA_MAX = 128  # evita DoS por senha gigante no hash
# Custo do Argon2id. Os padrões do argon2-cffi seguem a recomendação da RFC 9106; só
# baixamos nos testes automatizados (via env) pra não gastar segundos por usuário criado.
ARGON2_TIME = _int("OVITRAMPAS_ARGON2_TIME", 3)
ARGON2_MEM_KIB = _int("OVITRAMPAS_ARGON2_MEM_KIB", 65536)
ARGON2_PARALELISMO = _int("OVITRAMPAS_ARGON2_PARALELISMO", 4)

# --- entradas --------------------------------------------------------------------
JSON_MAX_BYTES = 1 * 1024 * 1024
UPLOAD_MAX_BYTES = _int("OVITRAMPAS_UPLOAD_MAX_BYTES", 5 * 1024 * 1024)
IMPORT_MAX_LINHAS = _int("OVITRAMPAS_IMPORT_MAX_LINHAS", 20000)
# Descompactado de um .xlsx (que é um zip): barra "zip bomb".
XLSX_MAX_DESCOMPACTADO = 60 * 1024 * 1024
# Escrita "cara" (importar, criar ciclo): por usuário, por minuto.
ESCRITA_PESADA_POR_MIN = _int("OVITRAMPAS_ESCRITA_PESADA_POR_MIN", 10)
