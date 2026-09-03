"""Parâmetros do modelo de risco semanal e dos alertas.

São só constantes por enquanto (não precisam de tela de admin no MVP), mas ficam
centralizadas aqui pra o grupo ajustar em UM lugar só quando dado real chegar e os
limiares precisarem ser calibrados com a GEVACZ.
"""

# Ciclos anteriores mínimos pra confiar numa média histórica. Com menos que isso,
# o risco fica "indisponivel" em vez de arriscar um número enganoso.
MIN_CICLOS_HISTORICO = 3

# Quantos ciclos anteriores entram na média histórica (janela móvel).
# 6 ciclos de 15 dias ~= 3 meses.
JANELA_HISTORICO_CICLOS = 6

# razao = contagem_atual / media_historica
LIMIAR_RISCO_MEDIO = 1.0   # acima disso -> risco "medio"
LIMIAR_RISCO_ALTO = 1.5    # acima disso -> risco "alto" E dispara alerta
