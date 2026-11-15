"""Cabeçalhos de segurança HTTP e limite de tamanho de corpo."""
from fastapi import Request
from fastapi.responses import JSONResponse

from seguranca import config

# CSP: só recursos do próprio site. Sem 'unsafe-inline' em script (o JS é arquivo externo, por
# isso o index.html não tem <script> inline) -- um XSS que injete <script> ou onclick= é bloqueado
# pelo navegador. `style-src-attr 'unsafe-inline'` cobre só os style="" gerados pelo JS (largura
# de barras etc.); <style> de verdade continua restrito a arquivo do próprio site.
CSP = "; ".join([
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self'",
    "style-src-attr 'unsafe-inline'",
    "img-src 'self' data:",
    "font-src 'self'",
    "connect-src 'self'",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
])

# Só quando OVITRAMPAS_DOCS=1: o Swagger UI carrega JS/CSS de CDN.
CSP_DOCS = "; ".join([
    "default-src 'self'",
    "script-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'",
    "style-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'",
    "img-src 'self' data: https://fastapi.tiangolo.com",
    "connect-src 'self'",
    "frame-ancestors 'none'",
])

CABECALHOS_FIXOS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "geolocation=(), camera=(), microphone=(), payment=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}

CAMINHOS_DOCS = ("/docs", "/redoc", "/openapi.json")
CAMINHOS_ESTATICOS_EXT = (".html", ".js", ".css", ".geojson", ".svg", ".png", ".ico", ".webmanifest")
METODOS_COM_CORPO = {"POST", "PUT", "PATCH", "DELETE"}


def _e_estatico(caminho: str) -> bool:
    return caminho == "/" or caminho.endswith(CAMINHOS_ESTATICOS_EXT)


async def cabecalhos_de_seguranca(request: Request, call_next):
    caminho = request.url.path
    resposta = await call_next(request)

    for nome, valor in CABECALHOS_FIXOS.items():
        resposta.headers[nome] = valor
    eh_docs = config.DOCS_ATIVAS and caminho.startswith(CAMINHOS_DOCS)
    resposta.headers["Content-Security-Policy"] = CSP_DOCS if eh_docs else CSP
    if config.HTTPS:
        resposta.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

    if _e_estatico(caminho):
        # Arquivos do próprio frontend (sem dado de ninguém): revalidar sempre, pra um
        # `git pull` não ficar escondido atrás de cache heurístico do navegador.
        resposta.headers["Cache-Control"] = "no-cache"
    else:
        # Respostas da API são dado de usuário: nunca ficam em cache de navegador/proxy.
        resposta.headers["Cache-Control"] = "no-store"
        resposta.headers["Pragma"] = "no-cache"
    return resposta


async def limitar_tamanho_do_corpo(request: Request, call_next):
    """Recusa cedo requisições com corpo grande demais (declarado em Content-Length)."""
    if request.method in METODOS_COM_CORPO:
        if request.url.path == "/coleta/importar":
            limite = config.UPLOAD_MAX_BYTES + 64 * 1024  # arquivo + campos do formulário
        else:
            limite = config.JSON_MAX_BYTES
        declarado = request.headers.get("content-length")
        if declarado and declarado.isdigit() and int(declarado) > limite:
            return JSONResponse({"detail": "Corpo da requisição grande demais."}, status_code=413)
    return await call_next(request)
