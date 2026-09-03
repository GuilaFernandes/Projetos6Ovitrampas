# Módulo de leitura (visão computacional)

Fora do escopo principal nesta fase -- tratado como extra, conforme decisão do
grupo em 2026-09. Se/quando for retomado: recebe imagem, roda o modelo, retorna
contagem + confiança; o técnico confirma/corrige, e é essa contagem confirmada
que entra em `coleta/service.py::registrar_coleta` (mesma função que qualquer
outra entrada de dado usa) -- não precisa mudar `previsao` nem `dashboard` quando
este módulo for implementado.
