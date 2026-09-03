# Ovitrampas — Resumo do Case (Projeto 6, CESAR School)

Documento de referência com tudo decidido até agora. Use como instruções/conhecimento do Projeto Claude dedicado a este trabalho.

## Time e prazo

- Grupo de 6 estudantes de Sistemas de Informação (CESAR School).
- 1 mês de prazo para entregar o MVP.

## Contexto do case

**Cliente:** Secretaria Executiva de Vigilância em Saúde do Recife, via Gerência de Vigilância Ambiental e Controle de Zoonoses (GEVACZ).

**Problema:** A leitura das palhetas das ovitrampas (armadilhas para detectar infestação do Aedes aegypti) é manual. Técnicos contam os ovos um a um, digitam em planilhas Excel e encaminham aos Distritos Sanitários.

**Números-chave:**
- 2.871 ovitrampas em 86 bairros do Recife.
- 24 ciclos de monitoramento por ano (15 dias cada).
- ~68.904 palhetas processadas manualmente por ano.
- 15 a 25 dias entre a coleta e o dado chegar às equipes de vigilância.
- Problema existe desde 2017, quando o monitoramento por ovitrampas foi implantado.

**Consequência:** resposta lenta das ações de controle contra dengue, chikungunya e zika, com menor capacidade de identificar áreas críticas a tempo.

**Ideia de solução pedida no desafio original:** plataforma digital integrada — app de leitura automática das palhetas (visão computacional), app de coleta e digitação em campo (geolocalizado), dashboard com mapas de calor e indicadores, e IA preditiva cruzando dados climáticos.

## Decisão de escopo: visão-alvo vs. MVP real

A arquitetura ideal para produção seria **orientada a eventos (event-driven)**, com pipeline (pipe-and-filter) para o processamento de imagem e módulos organizados como microserviços — o que resolveria bem processamento assíncrono de alto volume, sincronização offline no campo, e alertas automáticos por threshold.

**Mas para 1 mês com 6 pessoas, isso é over-scope.** Decisão: construir um **monólito modularizado por domínio**, não um monólito em camadas técnicas — porque com 6 pessoas trabalhando em paralelo, dividir por domínio evita conflito de merge; dividir por camada técnica (apresentação/negócio/dados) faz todo mundo esbarrar nos mesmos arquivos.

### Atualização de escopo — 2026-09

Depois de rodar com o escopo inicial, o grupo reavaliou a prioridade de duas ideias que antes estavam só no "próximos passos" do pitch, e decidiu trazê-las (bem simplificadas) para dentro do MVP, empurrando a visão computacional pra condição de **extra**:

- **Leitura automática de palhetas por visão computacional** (`app_leitura`/`ml` nos diagramas) deixa de ser núcleo do MVP e vira extra — só é retomada se sobrar tempo depois do essencial pronto. A tela de coleta continua existindo com digitação manual da contagem.
- **Modelo Preditivo Semanal** entra no MVP, mas simplificado: é uma **regra estatística explicável** (razão entre a contagem do ciclo atual e a média dos últimos ciclos do mesmo bairro), não um modelo de IA preditiva treinado nem cruzado com dado climático — isso continua fora do MVP (ver "não implementado" abaixo). A razão da simplificação: ainda não existe dataset histórico real, e mesmo com 1 ano inteiro de coleta são só ~24 ciclos por bairro — pouco para série temporal/ML de verdade. Uma regra explicável também é mais fácil de um supervisor confiar e agir sem entender a matemática por trás.
- **Automação de alertas para agentes de campo/supervisores de distrito** entra no MVP, mas simplificada para **notificação só dentro do próprio app** (uma central de alertas no dashboard que o supervisor de distrito confere) — sem WhatsApp nem e-mail via webhook nesta fase. Motivo: WhatsApp pela API oficial da Meta exige aprovação de negócio (processo que não cabe em 1 mês); e-mail via webhook (ex. Resend/SendGrid) e WhatsApp via sandbox de teste (Twilio) ficam documentados como extra caso sobre tempo.
- O alerta dispara quando a contagem de um bairro no ciclo atual ultrapassa 1,5x a média histórica (limiar configurável, a calibrar com a GEVACZ quando houver dado real).

Foi criado um esqueleto de backend (`backend/`, módulo `previsao/` + rotas em `dashboard/`) já rodando com dado sintético (ainda não há histórico real da Secretaria) — ver `backend/README.md` para todas as decisões técnicas e pendências.

### O que entra no MVP
- App/tela de coleta: registro por armadilha, ciclo e bairro (sem geolocalização sofisticada), com digitação manual da contagem de ovos.
- Modelo preditivo semanal: projeção de risco por bairro (baixo/médio/alto) recalculada toda semana a partir do histórico já coletado — regra estatística, não IA treinada.
- Automação de alertas: central de alertas no dashboard, agrupada por Distrito Sanitário, disparada quando um bairro ultrapassa a média histórica.
- Dashboard simples: indicador por bairro/ciclo (gráfico ou tabela já prova o ponto, não precisa de mapa de calor geoespacial completo) + central de alertas.

### O que fica só no pitch como "próximos passos" (não implementar agora)
- Leitura automática de palhetas por visão computacional (extra — só se sobrar tempo).
- Sincronização offline no app de campo.
- Alertas por WhatsApp/e-mail via webhook (a central de alertas no app é o canal real do MVP).
- IA preditiva cruzando dados climáticos (chuva, temperatura, umidade) — o modelo do MVP usa só o histórico de coletas.
- Mapas de calor geoespaciais ricos.
- Arquitetura de microserviços de fato / event bus / fila de mensagens (o job semanal de previsão roda in-process, com APScheduler).

## Estrutura de módulos (monólito modularizado)

```
ovitrampas/
├── leitura/       # extra nesta fase — receberia imagem, rodaria o modelo, retornaria contagem + confiança
├── coleta/        # registra armadilha/ciclo/bairro; fonte de dado pro módulo de previsão
├── previsao/      # calcula risco semanal por bairro (regra estatística) e gera alertas
├── dashboard/      # agrega dados dos outros módulos; indicadores + central de alertas
├── shared/        # modelos de dado e utilidades usados por mais de um módulo
└── db/            # schema, migrações e seed de dado sintético
```

Regra: cada módulo só se comunica com os outros por função/endpoint bem definido — nunca acessando direto o banco ou o código interno de outro módulo. `previsao` só lê os dados de `coleta` através das funções públicas de `coleta/service.py`, nunca faz query direta nas tabelas de coleta.

## Diagramas C4 (versão genérica, sem nomear ferramentas específicas)

### Contexto

```mermaid
%%{init: {'theme': 'neutral'}}%%
C4Context
    title Contexto - Plataforma de Monitoramento de Ovitrampas

    Person(tecnico, "Técnico de Laboratório", "Recebe as palhetas e confere a contagem de ovos")
    Person(agente, "Agente de Campo", "Instala e recolhe as ovitrampas nos bairros")
    Person(supervisor, "Supervisor de Distrito Sanitário", "Consulta a central de alertas quando um bairro do seu distrito ultrapassa a média histórica de ovos")
    Person(gestor, "Gestor GEVACZ", "Analisa indicadores e prioriza áreas de ação")

    System(plataforma, "Plataforma de Monitoramento de Ovitrampas", "Automatiza leitura de ovos, coleta em campo, projeção semanal de risco por bairro e alertas, e geração de indicadores")

    System_Ext(clima, "Fonte de Dados Climáticos", "Fornece chuva, temperatura e umidade — extra, não usada no modelo de risco simplificado do MVP")
    System_Ext(sala, "Sala de Situação", "Sistema existente de indicadores de saúde")

    Rel(tecnico, plataforma, "Envia fotos das palhetas e confirma contagens")
    Rel(agente, plataforma, "Registra instalação/retirada das armadilhas")
    Rel(supervisor, plataforma, "Consulta a central de alertas do seu distrito")
    Rel(gestor, plataforma, "Consulta mapas de calor e relatórios")
    Rel(plataforma, clima, "Consulta dados climáticos (extra)")
    Rel(plataforma, sala, "Envia indicadores consolidados")
```

### Containers

```mermaid
%%{init: {'theme': 'neutral'}}%%
C4Container
    title Containers - Plataforma de Monitoramento de Ovitrampas

    Person(tecnico, "Técnico de Laboratório")
    Person(agente, "Agente de Campo")
    Person(supervisor, "Supervisor de Distrito Sanitário")
    Person(gestor, "Gestor GEVACZ")

    Container_Boundary(plataforma, "Plataforma de Monitoramento") {
        Container(app_leitura, "App de Leitura (extra)", "Aplicativo Mobile", "Captura foto da palheta e exibe a contagem sugerida pela IA — fora do núcleo do MVP nesta fase")
        Container(app_coleta, "App de Coleta", "Aplicativo Mobile", "Registra instalação/retirada da armadilha com geolocalização")
        Container(api, "API Backend", "Serviço de Aplicação", "Orquestra requisições, autentica usuários, agrega dados")
        Container(ml, "Serviço de IA (extra)", "Modelo de Detecção de Imagem", "Detecta e conta ovos nas imagens das palhetas — fora do núcleo do MVP nesta fase")
        Container(previsao, "Serviço de Previsão de Risco", "Módulo do Backend (síncrono)", "Calcula semanalmente o risco por bairro (regra estatística sobre o histórico de coletas) e gera alertas quando a contagem ultrapassa a média histórica")
        ContainerDb(db, "Banco de Dados", "Armazenamento Estruturado", "Armazena leituras, localizações, histórico por ciclo, projeções de risco e alertas")
        Container(storage, "Storage de Imagens (extra)", "Armazenamento de Arquivos", "Guarda as fotos originais das palhetas")
        Container(dashboard, "Dashboard Web", "Aplicação Web", "Indicadores por bairro/ciclo e central de alertas para os supervisores de distrito")
    }

    System_Ext(clima, "Fonte de Dados Climáticos (extra)")

    Rel(tecnico, app_leitura, "Usa")
    Rel(agente, app_coleta, "Usa")
    Rel(supervisor, dashboard, "Consulta a central de alertas")
    Rel(gestor, dashboard, "Usa")
    Rel(app_leitura, api, "Envia foto")
    Rel(app_coleta, api, "Envia registro")
    Rel(api, ml, "Solicita contagem (extra)")
    Rel(api, previsao, "Solicita cálculo de risco e consulta alertas")
    Rel(previsao, db, "Lê histórico de coletas; grava risco e alertas")
    Rel(api, db, "Lê e grava dados")
    Rel(api, storage, "Armazena/recupera imagens (extra)")
    Rel(dashboard, api, "Consulta indicadores e central de alertas")
    Rel(api, clima, "Consulta dados climáticos (extra)")
```

## Ideação já feita

### Brainwriting (4 rodadas, construindo uma sobre a outra)
1. Núcleo do MVP: app com IA de visão computacional para contar ovos; scanner de bancada como alternativa mais precisa; modelo híbrido IA sugere + técnico confirma.
2. Coleta em campo: QR code por armadilha; geolocalização automática; modo offline (fora do MVP, mas registrado como ideia).
3. Dashboard e decisão: mapa de calor por ciclo; alertas por threshold; relatório automático para os Distritos Sanitários.
4. IA preditiva e escala: cruzamento com dados climáticos; piloto em poucos bairros antes de escalar; reaproveitar o modelo para outros vetores no futuro.

### Crazy 8s (tela de leitura/confirmação da contagem)
1. Overlay direto na foto com círculos sobre os ovos detectados.
2. Semáforo de confiança (verde/amarelo/vermelho).
3. Swipe estilo Tinder para confirmar/mandar para releitura.
4. Antes/depois lado a lado (foto original vs. marcada pela IA).
5. Fila só das palhetas com confiança baixa da IA.
6. Contagem por voz como fallback.
7. Timeline de ciclos anteriores da mesma armadilha.
8. Barra de produtividade do lote do dia.

### Técnica sugerida para o grupo todo (6 pessoas): 6-3-5
Cada um escreve 3 ideias em 5 minutos, passa a folha adiante, próxima pessoa constrói em cima do que já está lá, por 6 rodadas. Sementes sugeridas por pessoa: leitura automática, app de coleta, dashboard/mapa de calor, IA preditiva, arquitetura/infra, experiência do agente/gestor.

## Julgamento técnico a manter (engenharia de dados/IA)

- Confirmar que existe dataset de palhetas rotuladas (imagem + contagem correta) antes de prometer o modelo de leitura (extra).
- Ovos sobrepostos/clusterizados são o maior risco técnico do módulo de leitura, quando ele for retomado — validar isso cedo com imagens reais difíceis.
- Usar visão computacional ali não é over-engineering: o dado de entrada é imagem não-estruturada, então já é a ferramenta certa desde o início — mas por isso mesmo tem custo de dado rotulado que o cronograma de 1 mês não cobre agora.
- Todo resultado da IA de leitura deve carregar um score de confiança, para sustentar o fluxo "técnico confirma ou corrige" (quando o módulo for retomado).
- Ao retreinar com contagens corrigidas manualmente, nunca deixar a mesma palheta aparecer em treino e teste (evitar vazamento de dado).
- **Modelo preditivo semanal:** sem histórico real ainda, qualquer coisa além de uma regra estatística simples seria ilusão de progresso — por isso o MVP usa razão contagem-atual/média-histórica em vez de um modelo treinado. Bairro sem histórico suficiente (menos que o mínimo de ciclos configurado) fica marcado como "risco indisponível", nunca com um número inventado.
- Todo indicador do dashboard deve responder "quem toma que decisão olhando pra isso" — sem gráfico bonito sem dono. A central de alertas já nasce com essa resposta: o supervisor de distrito, decidindo se aciona o distrito sanitário.
- Já foi explorado (fora deste resumo de arquitetura) uma investigação mais profunda de arquitetura de geolocalização (client-side, IP-based, stack de produção) — relevante se o grupo decidir avançar a coleta em campo além do MVP.

## Skill para o Claude Code

Foi criada a skill **`ovitrampas-mvp-builder`**, que carrega todo esse contexto e essas restrições de escopo para dentro do Claude Code, guiando a construção do código com julgamento de engenheiro(a) de dados/IA. Arquivos: `ovitrampas-mvp-builder.skill` (instalável direto) e `ovitrampas-mvp-builder-SKILL.md` (para colocar manualmente em `.claude/skills/` do repositório). A implementação de código deste projeto (incluindo o esqueleto de `previsao`/`dashboard` já iniciado em `backend/`) é feita no Claude Code, não nesta conversa de planejamento.

## Como usar este documento

Cole este arquivo como **instruções do projeto** ou anexe como **conhecimento do projeto** no novo Claude Project dedicado a este case. Isso dá a qualquer conversa nova dentro do projeto o contexto completo sem precisar reexplicar do zero.
