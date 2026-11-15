"""Controle de acesso por perfil (RBAC) -- mínimo privilégio.

A matriz fica num lugar só, em forma de dado, pra ser fácil de auditar (e de testar:
tests/test_seguranca_acesso.py varre esta tabela). O frontend também a recebe via
/auth/me, mas só pra esconder botão -- quem manda é o servidor, em CADA rota.
"""

PAPEIS = ("admin", "analista", "supervisor", "agente", "gestor")

# permissões (strings) usadas nas rotas via `exige("...")`
LER = "ler"
REGISTRAR_COLETA = "coleta:registrar"
CRIAR_CICLO = "ciclo:criar"
IMPORTAR = "coleta:importar"
RECALCULAR = "risco:recalcular"
GERIR_ALERTAS = "alerta:gerir"
GERIR_USUARIOS = "usuarios:gerir"
VER_AUDITORIA = "auditoria:ver"

PERMISSOES_POR_PAPEL: dict[str, frozenset[str]] = {
    # tudo, inclusive usuários e trilha de auditoria
    "admin": frozenset({LER, REGISTRAR_COLETA, CRIAR_CICLO, IMPORTAR, RECALCULAR, GERIR_ALERTAS, GERIR_USUARIOS, VER_AUDITORIA}),
    # analista de vigilância: traz dado novo (ciclos/planilhas) e recalcula o risco
    "analista": frozenset({LER, REGISTRAR_COLETA, CRIAR_CICLO, IMPORTAR, RECALCULAR}),
    # supervisor de distrito: trata alertas (só do próprio distrito, se tiver um)
    "supervisor": frozenset({LER, GERIR_ALERTAS}),
    # agente de campo: lança a contagem das palhetas
    "agente": frozenset({LER, REGISTRAR_COLETA}),
    # gestor: só consulta (painéis e indicadores)
    "gestor": frozenset({LER}),
}


def permissoes_do_papel(papel: str) -> frozenset[str]:
    # papel desconhecido (dado corrompido/removido) => nenhuma permissão, nunca "tudo".
    return PERMISSOES_POR_PAPEL.get(papel, frozenset())
