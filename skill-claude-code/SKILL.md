---
name: ovitrampas-mvp-builder
description: 'Traz julgamento de engenheiro(a) de dados e engenheiro(a) de IA para construir, no Claude Code, as aplicações da Plataforma de Monitoramento de Ovitrampas (case do Projeto 6, CESAR School, Secretaria de Saúde do Recife) - app de leitura de palhetas com visão computacional, app de coleta de dados de campo e dashboard de indicadores. Aplica o escopo de MVP acordado com o grupo - 1 mês de prazo, 6 pessoas, arquitetura de monólito modularizado por domínio (Leitura, Coleta, Dashboard), sem microserviços, filas de eventos ou sincronização offline nesta fase. Use esta skill sempre que o usuário pedir para começar, estruturar, codar, revisar ou avançar qualquer parte dessa aplicação - contagem de ovos, modelo de detecção de imagem, API, banco de dados, dashboard, testes - mesmo sem dizer "ovitrampas" ou "MVP" explicitamente, se o contexto for este projeto.'
---

# Ovitrampas MVP Builder — julgamento de engenheiro(a) de dados/IA

Esta skill existe pra evitar dois erros opostos: construir menos do que o case pede, ou construir a versão "de produção" (microserviços, filas, IA preditiva) que 6 pessoas não terminam em 1 mês. O trabalho aqui é entregar o núcleo que prova o valor da solução, documentando o resto como visão futura.

## Contexto do problema (por que isso existe)

A Secretaria de Saúde do Recife lê manualmente ~68.904 palhetas de ovitrampas por ano, contando ovos de Aedes aegypti um a um. Entre a coleta e o dado chegar pras equipes de vigilância, leva de 15 a 25 dias — tempo demais pra agir contra dengue/chikungunya/zika. O objetivo do MVP é provar que dá pra cortar drasticamente esse tempo com IA de visão computacional + um fluxo digital simples, não entregar a plataforma completa que a Secretaria descreveu no desafio.

## Restrições de escopo — não fugir disso sem o grupo decidir explicitamente

- **Prazo:** 1 mês. **Time:** 6 pessoas, provavelmente dividindo com outras matérias.
- **Arquitetura:** monólito modularizado por domínio — três módulos (`leitura`, `coleta`, `dashboard`), cada um em sua própria pasta/pacote, comunicando-se só por função ou endpoint bem definido. Nenhum módulo acessa direto o banco ou o código interno de outro.
- **IA chamada de forma síncrona**, dentro do próprio backend — sem fila de mensagens, sem serviço de inferência separado.
- **Fora do MVP** (documentar como "próximos passos", não implementar): sincronização offline no app de campo, alertas automáticos em tempo real, IA preditiva cruzando clima, mapas de calor geoespaciais ricos, microserviços de fato.

Se o usuário pedir algo dessa lista de "fora do MVP", lembre do prazo antes de implementar, e pergunte se é intencional expandir o escopo.

## Estrutura de módulos recomendada

```
ovitrampas/
├── leitura/       # recebe imagem, roda o modelo, retorna contagem + confiança
├── coleta/        # registra armadilha/ciclo/bairro, sem geolocalização sofisticada no MVP
├── dashboard/     # agrega dados dos outros dois módulos, exibe indicadores por bairro/ciclo
├── shared/        # modelos de dado e utilidades usados por mais de um módulo
└── db/            # schema e migrações
```

Cada módulo deve poder ser explicado, testado e demonstrado sozinho — isso é o que permite 6 pessoas trabalharem em paralelo sem travar o merge dos outros.

## Julgamento de engenheiro(a) de dados/IA a aplicar

- **Confirme o dataset antes de prometer o modelo.** Sem imagens reais de palhetas com contagem correta (rótulo confiável), qualquer código de IA é ilusão de progresso. Pergunte isso antes de escrever a primeira linha do módulo de leitura.
- **Ovos sobrepostos/clusterizados são o maior risco técnico do projeto.** Valide isso cedo, com poucas imagens reais difíceis, antes de construir o resto do pipeline ao redor de um modelo que ainda não lida bem com o caso comum.
- **Aqui, usar visão computacional não é over-engineering** — o dado de entrada é imagem não-estruturada, então pular direto pra essa camada da escada de complexidade é a escolha certa, diferente de outros casos onde ML seria exagero.
- **Todo resultado da IA carrega um score de confiança.** É isso que permite o fluxo "técnico confirma ou corrige" sem exigir 100% de acurácia do modelo — não construa a tela de leitura sem esse campo.
- **Nunca vaze dado de validação humana pro treino sem separar por palheta/ciclo.** Ao (re)treinar o modelo com contagens já corrigidas manualmente, garanta que a mesma palheta não apareça em treino e teste.
- **Todo indicador do dashboard responde "quem olha isso e faz o quê".** Se ninguém no grupo consegue responder, é gráfico bonito, não indicador — corte ou simplifique.

## Stack sugerida pro MVP (ajuste ao que o grupo já sabe — isso não é dogma)

- **Backend:** uma linguagem/framework só, o que o grupo tiver mais confiança — se o modelo de visão computacional é em Python, o backend em Python evita fricção de integração.
- **Banco de dados:** relacional simples (SQLite pra desenvolvimento local, Postgres se precisar de algo mais robusto) — nada além disso é necessário pro volume de um piloto de 1 mês.
- **Front-end:** web responsivo único em vez de apps nativos separados para leitura e coleta — nativos custam tempo de setup que o prazo não permite.
- **Modelo de IA:** o modelo de detecção já em uso pelo grupo, servido como uma chamada de função dentro do próprio backend — não como serviço separado.

## Checklist antes de considerar um módulo "pronto" pro pitch

- [ ] Rodou com pelo menos algumas imagens/reais do case, não só dado sintético.
- [ ] O técnico consegue corrigir uma contagem errada da IA pela interface, sem editar banco na mão.
- [ ] Uma correção ou novo registro aparece no dashboard sem passo manual extra.
- [ ] Dá pra explicar o módulo em 1 minuto pra alguém que não escreveu o código.

## Como comunicar decisões técnicas durante o build

Ao propor ou justificar uma escolha técnica pro grupo, siga: **Contexto** (que decisão isso resolve) → **Método** (o suficiente pra confiarem, sem jargão à toa) → **Resultado/estado atual** → **Ressalva** (o que ainda não foi testado) → **Próximo passo**. Evite prosa genérica — números e trade-offs concretos, sem floreio.
