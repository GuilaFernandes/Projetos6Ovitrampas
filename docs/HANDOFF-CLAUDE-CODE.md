# Handoff para o Claude Code — Modelo Preditivo Semanal + Alertas (Ovitrampas, Projeto 6)

Este documento reúne tudo que foi decidido nesta sessão de planejamento para você (Guila) colar/anexar numa sessão do **Claude Code**, que é onde a implementação de código deste projeto deve continuar. Ele complementa — não substitui — o `docs/resumo-projeto.md` e o `backend/README.md` já existentes no repositório; leia estes dois arquivos também, principalmente se a sessão do Claude Code não tiver acesso à pasta inteira.

A skill **`ovitrampas-mvp-builder`** (em `skill-claude-code/`, na raiz do repositório) já carrega o contexto geral do case — instale/ative ela na sessão do Claude Code antes de pedir para codar, se ainda não tiver feito isso.

---

## 1. Contexto do case (resumido)

**Cliente:** Secretaria Executiva de Vigilância em Saúde do Recife, via GEVACZ (Gerência de Vigilância Ambiental e Controle de Zoonoses).

**Problema:** leitura manual de ~68.900 palhetas de ovitrampas/ano, 2.871 armadilhas em 86 bairros, 24 ciclos de 15 dias/ano. Leva 15–25 dias entre a coleta e o dado chegar às equipes de vigilância — tempo demais para agir contra dengue/chikungunya/zika.

**Time e prazo:** 6 estudantes de Sistemas de Informação (CESAR School), 1 mês para o MVP.

## 2. Decisão de arquitetura (já tomada, não reabrir sem o grupo)

- **Monólito modularizado por domínio** (não microserviços, não orientado a eventos) — decisão registrada em `Justificativa de Arquitetura.docx`: prazo curto, módulos compartilham o mesmo core de dados, volume médio de dado (~68,9 mil palhetas/ano não exige escalar), e modularizar por domínio já dá a separação de responsabilidades sem o custo de infraestrutura de microserviços.
- **Particionamento por domínio**, conforme `Rascunho de Componentes.docx`: reflete o fluxo real (coleta → contagem → análise → integração), isolando os atributos de qualidade mais exigentes de cada etapa.
- **Atributos arquiteturais priorizados** (da Matriz de Priorização do grupo):
  - Nota 5 (críticos): Interoperabilidade, Precisão, Integridade dos dados.
  - Nota 4 (alta importância): Eficiência, Tolerância a falhas.
  - Nota 3 e 1 (secundários): Escalabilidade, Portabilidade.
- **IA síncrona**, dentro do próprio backend — sem fila de mensagens, sem serviço de inferência separado.
- **Stack decidida nesta sessão:** Python + FastAPI no backend (facilita reaproveitar o modelo de visão computacional, que também é Python, quando ele for retomado). Banco: SQLite em dev (já em uso no esqueleto), Postgres é a opção de produção se precisar de algo mais robusto (citada no rascunho de componentes original).

## 3. Atualização de escopo desta sessão (2026-09)

O grupo tinha planejado inicialmente deixar "alertas automáticos" e "IA preditiva cruzando clima" só como ideias de pitch (fora do MVP), com a visão computacional (leitura automática das palhetas) como núcleo do MVP. **Isso mudou nesta sessão**, dado o prazo de 1 mês:

| Feature | Status anterior | Status agora |
|---|---|---|
| Leitura automática de palhetas (visão computacional) | Núcleo do MVP | **Extra** — só se sobrar tempo |
| Modelo preditivo semanal de risco por bairro | Fora do MVP (pitch) | **Dentro do MVP**, simplificado |
| Alertas automáticos para agentes/supervisores | Fora do MVP (pitch) | **Dentro do MVP**, simplificado |

### 3.1 Modelo Preditivo Semanal — especificação

**Não é um modelo de ML treinado.** É uma regra estatística explicável, por dois motivos: (1) ainda não existe dataset histórico real da Secretaria; (2) mesmo com 1 ano inteiro de coleta, são só ~24 ciclos por bairro — pouco para série temporal/ML robusto. Uma regra explicável também é mais fácil de um supervisor confiar e agir sem entender a matemática por trás. Cruzar com dado climático continua **fora do MVP**.

**Fórmula:**
```
razao = contagem_do_ciclo_atual_no_bairro / média_das_últimas_N_ciclos_do_mesmo_bairro
```
- `razao > 1.5` → risco **alto** (dispara alerta)
- `razao > 1.0` → risco **médio**
- caso contrário → risco **baixo**
- menos que `MIN_CICLOS_HISTORICO` (sugestão: 3) ciclos anteriores disponíveis → risco **indisponível** (nunca inventar um número sem base estatística suficiente)
- `N` = `JANELA_HISTORICO_CICLOS` (sugestão: 6 ciclos ≈ 3 meses)

**Cadência:** recalculado toda semana (job agendado, ex. `APScheduler` in-process, sem infra de fila) — mesmo que o ciclo de coleta seja de 15 dias, a ideia é que a projeção fique sempre atualizada com o dado mais recente disponível. Ter também um endpoint para disparar o recálculo manualmente (essencial para demonstrar em pitch, já que não dá para esperar uma semana de verdade).

**Pendência para o grupo:** os limiares (1.0 / 1.5), a janela (6 ciclos) e o mínimo de histórico (3 ciclos) são um ponto de partida — calibrar com alguém da vigilância em saúde assim que houver dado real para validar.

### 3.2 Automação de Alertas — especificação

**Canal do MVP: só dentro do próprio app** (central de alertas no dashboard) — **sem WhatsApp nem e-mail via webhook nesta fase.** Decisão explícita do Guila nesta sessão: WhatsApp pela API oficial da Meta exige aprovação de negócio (processo que não cabe em 1 mês); e-mail via webhook (Resend/SendGrid) e WhatsApp via sandbox de teste (Twilio) ficam documentados como extra, só se sobrar tempo depois do essencial pronto.

**Gatilho:** quando o cálculo do modelo preditivo (acima) resulta em risco "alto" para um bairro, gerar um registro de alerta.

**Roteamento:** alertas agrupados por **Distrito Sanitário** (cada bairro pertence a um distrito) — é para o supervisor de distrito que o pedido original pedia o aviso. **Atenção:** os nomes reais dos Distritos Sanitários do Recife/GEVACZ não foram confirmados nesta sessão — o código usa nomes placeholder, substituir assim que o grupo tiver a divisão oficial.

**Fluxo esperado na tela:** supervisor de distrito abre a central de alertas no dashboard → vê alertas não resolvidos do seu distrito, mais recentes primeiro (bairro, contagem atual, média histórica, razão) → pode marcar como visto/em ação/resolvido.

## 4. Diagramas C4 atualizados

Os arquivos-fonte já estão em `diagramas-c4/c4-contexto.mermaid` e `diagramas-c4/c4-containers.mermaid` (e embutidos no `resumo-projeto.md`). Resumo do que mudou: adicionado o container **Serviço de Previsão de Risco**, marcados como **(extra)** o App de Leitura, o Serviço de IA, o Storage de Imagens e a Fonte de Dados Climáticos, e adicionada a persona **Supervisor de Distrito Sanitário** consultando a central de alertas.

Existe também um C4 mais antigo em formato draw.io (`Atividades Segunda/03- Diagramação C4`, editável em app.diagrams.net) de uma fase anterior do projeto, com um particionamento diferente (5 componentes: Coleta em Campo, Motor de Visão Computacional, Módulo de Laboratório e Validação, Painel de Gestão e Indicadores, Barramento de Interoperabilidade). O `resumo-projeto.md` e os `.mermaid` atuais são a versão vigente — use-os como referência principal.

## 5. Estado atual do código (o que já existe em `backend/`)

Foi criado um esqueleto funcional (dependências testadas, instalam sem erro) em Python/FastAPI, seguindo a estrutura de módulos do monólito:

```
backend/
├── leitura/README.md   # marcador — extra nesta fase, sem lógica
├── coleta/              # Distrito, Bairro, Armadilha, Ciclo, Coleta (SQLAlchemy) + service + router
├── previsao/            # RiscoBairro, Alerta (models) + service (regra estatística) + scheduler (job semanal) + router
├── dashboard/           # endpoints de indicadores + central de alertas
├── shared/               # database.py (engine/sessão), config.py (limiares)
├── db/seed.py             # gera dado sintético (histórico + 1 ciclo com "surto" simulado em 2 bairros)
├── main.py, requirements.txt, README.md
```

`backend/README.md` documenta cada decisão técnica em detalhe (por que regra estatística e não ML, por que só alerta no app, por que "setor" virou "bairro" agrupado por distrito, etc.) — leia antes de mexer no código.

**O que foi validado nesta sessão:** `pip install -r requirements.txt` funciona (FastAPI, SQLAlchemy, APScheduler, Pydantic instalam certinho). **O que não foi validado:** rodar `python -m db.seed` e o servidor de verdade — a tentativa aqui bateu num erro de I/O do SQLite específico da ponte remota usada nesta sessão de planejamento (gravação num drive montado por rede), não necessariamente um problema do código. **Primeira coisa a fazer no Claude Code:** rodar `python -m db.seed` e depois `uvicorn main:app --reload` localmente, e confirmar que o pipeline completo funciona (seed → `POST /previsao/recalcular` → `GET /dashboard/central-de-alertas` mostrando os 2 bairros com pico simulado).

## 6. Pendências / próximos passos (em ordem sugerida)

1. Rodar e validar o esqueleto de ponta a ponta (seed → recalcular → central de alertas) no ambiente real do Claude Code.
2. Escrever testes básicos para `previsao/service.py` (principalmente os casos de borda: histórico insuficiente, média histórica zero, razão exatamente no limiar).
3. Construir a tela/frontend do dashboard que consome `GET /dashboard/central-de-alertas` e `GET /dashboard/risco-por-bairro` — mesmo que simples (tabela), é o que prova a feature no pitch.
4. Confirmar com o grupo/GEVACZ os nomes reais dos Distritos Sanitários e a divisão bairro → distrito (hoje é placeholder no seed).
5. Calibrar `LIMIAR_RISCO_MEDIO` / `LIMIAR_RISCO_ALTO` / `JANELA_HISTORICO_CICLOS` / `MIN_CICLOS_HISTORICO` (em `shared/config.py`) quando houver dado real ou alguém da vigilância em saúde para validar.
6. Plugar dado real de coleta assim que a Secretaria disponibilizar — só popular as tabelas de `coleta/models.py`, nada em `previsao/`/`dashboard/` deveria precisar mudar.
7. Se sobrar tempo: e-mail via webhook como canal adicional de alerta; depois, visão computacional (`leitura/`) como extra.

## 7. O que explicitamente NÃO fazer agora (guarda-corpo de escopo)

- Não treinar/prometer um modelo de ML para a previsão — é regra estatística, documentado no item 3.1.
- Não integrar WhatsApp/e-mail de verdade — central de alertas no app é o canal do MVP.
- Não cruzar dado climático no modelo de risco.
- Não implementar sincronização offline, mapas de calor geoespaciais ricos, microserviços/event bus ou fila de mensagens.
- Se qualquer um desses parecer necessário durante a implementação, é sinal para parar e alinhar com o grupo antes de expandir escopo — o prazo é de 1 mês.
