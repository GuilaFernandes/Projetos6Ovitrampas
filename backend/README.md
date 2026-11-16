# Backend -- Previsão de risco semanal + alertas (MVP)

Este `backend/` implementa, dentro do monólito modularizado já decidido pelo
grupo (`leitura` / `coleta` / `dashboard` / `shared` / `db`), as duas features
novas pedidas em 2026-09 com prazo de 1 mês:

1. **Modelo Preditivo Semanal** -- módulo `previsao/`.
2. **Automação de Alertas para Agentes de Campo / Supervisores de Distrito** --
   mesmo módulo `previsao/` + tela `dashboard/central-de-alertas`.

A visão computacional (`leitura/`) fica como extra nesta fase -- só um README
placeholder, sem lógica.

## Como rodar

```bash
cd backend
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m db.seed          # popula dado sintético (histórico + 1 ciclo com "surto")
python -m seguranca.criar_usuario --username SEU_USUARIO --nome "Seu Nome" --papel admin
uvicorn main:app --reload
```

O sistema **exige login** e não vem com usuário nem senha padrão: o comando
`criar_usuario` (pede a senha no terminal) cria o primeiro administrador. Veja a
seção "Acesso, perfis e segurança" abaixo. O dado sintético é gerado na hora,
não depende de nada fora do repositório.

> Já tem um `ovitrampas.db` (com os dados reais)? Não precisa recriar nada: o
> sistema só **acrescenta** as tabelas novas (usuários, sessões, auditoria) a esse
> mesmo banco e um índice de integridade em `coletas`; os dados existentes não
> são alterados. Basta criar o primeiro admin e subir.

### Dado real de ovitrampas (GEVACZ), em vez do sintético

A GEVACZ mandou (2026-09) as primeiras planilhas reais de contagem de ovos.
Pra ver o app com esse dado, use `db.seed_real` no lugar de `db.seed`. O CSV
que ele lê já está commitado em `db/dados_ovitrampas/coletas.csv` (extraído
das planilhas originais do cliente, que não são commitadas), então isto roda
em qualquer máquina que clonar o repositório:

```bash
python -m db.seed_real
```

**Cobertura ainda é parcial** -- vem de duas planilhas com recortes diferentes:
- `Planilha OVT DS-I 2020.xls`: só o **Distrito Sanitário I**, mas com **26
  ciclos** de histórico (jan/2020 a jan/2021) -- dá pra calcular risco de
  verdade pros 7 bairros desse distrito.
- `ContagemOvos CICLO 26 - 2021...xlsx`: **todos os 8 distritos**, mas só
  **1 ciclo** (dez/2021-jan/2022) -- sem histórico suficiente ainda
  (`MIN_CICLOS_HISTORICO`), então os outros 46 bairros aparecem como risco
  **indisponível**, não é bug: é a base real dizendo "ainda não monitorei
  esse bairro tempo suficiente". Isso deve virar risco calculável assim que
  a GEVACZ mandar mais ciclos desses distritos.

Se chegar uma remessa nova do cliente, regere o CSV com (precisa instalar
`pip install -r requirements-dados.txt` primeiro -- pandas/openpyxl/xlrd só
são usados por este script, não pelo backend em si):

```bash
python -m db.extrair_ovitrampas_reais [planilha1.xls] [planilha2.xlsx]
```

Ver o cabeçalho de `db/seed_real.py` e `db/extrair_ovitrampas_reais.py` pra
entender decisões de normalização (nomes de bairro, numeração de ciclo).

Existe também `db.seed_proxy_arboviroses`, um seed alternativo com casos
confirmados de dengue/chikungunya/zika (SINAN) como *proxy* de contagem de
ovos -- foi usado antes da GEVACZ mandar dado real de ovitrampas e hoje só
serve de comparação/fallback (ver aviso no topo de
`db/seed_proxy_arboviroses.py`).

Pra trocar entre seeds, pare o servidor, apague `backend/ovitrampas.db` e
rode o que quiser -- todos escrevem nas mesmas tabelas de `coleta/models.py`.

Abra `http://localhost:8000/` -- é o dashboard (ver seção abaixo). Pra disparar o
modelo na hora em vez de esperar o job semanal, use o botão "Recalcular agora"
na tela, ou `POST http://localhost:8000/previsao/recalcular` direto.

Docs interativas (Swagger): ficam **desligadas por padrão** (expõem o mapa da API).
Em desenvolvimento, suba com `OVITRAMPAS_DOCS=1` (Windows PowerShell:
`$env:OVITRAMPAS_DOCS="1"`) e abra `http://localhost:8000/docs`.

## Acesso, perfis e segurança

Toda rota de dado exige sessão. Cada pessoa tem um **perfil**, e o servidor confere a
permissão em cada requisição (esconder botão na tela é só conveniência):

| Perfil | Pode |
|---|---|
| `admin` | tudo, inclusive usuários e trilha de auditoria |
| `analista` | criar ciclos, importar planilhas, registrar coletas, recalcular o risco |
| `supervisor` | tratar alertas (só os do próprio distrito, se tiver um) |
| `agente` | lançar a contagem das palhetas em campo |
| `gestor` | só consultar painéis e indicadores |

- **Primeiro admin:** `python -m seguranca.criar_usuario --username ... --nome "..." --papel admin`
  (senha pedida no terminal; `--senha-stdin` pra automação).
- **Demais usuários:** aba **Admin** (só admin). A senha temporária aparece uma única
  vez e a pessoa é obrigada a trocá-la no primeiro acesso.
- **Variáveis de ambiente** (todas opcionais; o padrão já é o seguro):

| Variável | Pra quê |
|---|---|
| `OVITRAMPAS_DB_URL` | outro banco (padrão: `sqlite:///./ovitrampas.db`, o de sempre) |
| `OVITRAMPAS_HTTPS=1` | atrás de HTTPS: cookie `Secure` + HSTS |
| `OVITRAMPAS_TRUST_PROXY=1` | só se houver proxy NOSSO na frente (usa o `X-Forwarded-For`) |
| `OVITRAMPAS_DOCS=1` | liga o Swagger (só em desenvolvimento) |
| `OVITRAMPAS_SESSAO_OCIOSA_MIN` / `_SESSAO_MAX_HORAS` | expiração por inatividade (30) / absoluta (8h) |
| `OVITRAMPAS_LOGIN_MAX_FALHAS` / `_LOGIN_BLOQUEIO_MIN` | bloqueio de conta (5 falhas → 15 min) |
| `OVITRAMPAS_UPLOAD_MAX_BYTES` / `_IMPORT_MAX_LINHAS` | limites de importação (5 MB / 20 000 linhas) |

O mapa completo de controles (OWASP, LGPD, ISO 27001), as **limitações conhecidas** e
as pendências estão em [`../docs/seguranca.md`](../docs/seguranca.md).

## Novas análises (ciclos e planilhas)

Dado novo da GEVACZ entra pela aba **Coleta**, sem mexer no banco na mão:

1. **Nova análise (novo ciclo):** abre um ciclo com início/fim (número automático). Ciclos
   novos seguem a ordem cronológica -- o modelo de risco usa essa ordem pra decidir o que é
   "anterior", então um ciclo novo não pode começar antes do mais recente.
2. **Importar planilha** (`.csv` ou `.xlsx`, até 5 MB): primeiro **simula** (nada é gravado) e
   mostra o que seria criado/atualizado/recusado; só grava ao confirmar, e **tudo ou nada**:
   uma linha com erro barra a importação inteira. Aceita o layout das planilhas
   "ContagemOvos ..." da GEVACZ (colunas `ID`, `Data início ciclo`, `Data fim ciclo`,
   `Quantidade manual`, `Distrito`, `Bairro`; acento e maiúsculas não importam). Contagem em
   branco = armadilha não coletada (não vira zero). Armadilha, bairro ou distrito que não
   existem são cadastrados se a linha trouxer bairro/distrito. Reimportar a mesma planilha
   **corrige** os valores, não duplica. As demais colunas da planilha (nomes e matrículas de
   agentes, endereços) **não são lidas nem guardadas**.
3. Depois de importar, o sistema recalcula o risco (quem tem permissão).

> **Análise parcial é normal.** Cada bairro é avaliado no **seu** ciclo mais recente com
> coleta, não no ciclo mais recente do sistema. Se um ciclo novo cobre só um distrito, os
> demais mantêm a última avaliação (o cartão avisa "sem coleta no ciclo N: vale o último
> dado") em vez de virarem "risco baixo" por terem 0 ovos.

`POST /coleta/ciclos` e `POST /coleta/importar` (multipart; `simular=true` é o padrão).

## Histórico por bairro

Na aba **Índices**, o painel "Histórico por bairro" mostra, pro bairro escolhido (ou pelo
botão "Ver histórico" nos cartões de Bairros e do Mapa): total de ovos por ciclo com a média
histórica, média por armadilha, e o **risco em cada ciclo** (razão contra os limiares). Tem
tabela com os mesmos números. `GET /dashboard/historico-bairro?bairro_id=N`. O risco de cada
ciclo é reconstruído pela **mesma função** do cálculo oficial (`previsao.service.avaliar_risco`),
então o gráfico nunca diverge do que o modelo diz (há teste cobrindo isso).

## Machine learning (modelo de risco)

O nível de risco de cada bairro (baixo / médio / alto) e os alertas vêm de um **Random Forest** treinado com a
**base de ovos do próprio sistema** (`ml/risco_rf.py`). Ele substituiu a regra estatística antiga na decisão.

- **O que ele prevê:** como o bairro fica no **próximo ciclo**, olhando o histórico até agora. "Alto" = mais de
  1,5× a média dos 6 ciclos anteriores; "médio" = mais de 1,0× (limiares em `shared/config.py`, os mesmos de sempre).
- **Só o passado:** entradas = totais dos 3 últimos ciclos, tendência, quanto está acima da média dos 6 últimos e
  o mês. Teste automático garante que o valor do ciclo previsto não entra nas entradas.
- **Treino:** todos os pares (bairro, ciclo) com ao menos 3 ciclos de histórico, juntos; em memória (alguns
  décimos de segundo) e retreinado sozinho quando entram dados novos. Sem arquivo de modelo (pickle).
- **Avaliação honesta (validação temporal "walk-forward"):** para cada um dos últimos 12 ciclos treina só com os
  anteriores e prevê aquele. A tela **Índices → Modelo de risco** mostra os números e os avisos.
- **Chance de risco alto** (`risco_bairro.prob_alto`): fração das árvores que votaram "alto"; aparece nos cartões.
- A contagem, a média e a razão continuam na tela como **informação**; não decidem mais o nível. O histórico do
  bairro mostra "como cada ciclo ficou" (nível *observado*).

**Limite importante (medido, não escondido):** só 6 dos 53 bairros têm histórico longo (27 ciclos), ou seja,
~144 exemplos. Com tão pouco, o modelo prevê pouco acima do acaso (AUC ≈ 0,65; acerta ~24% dos 3 níveis; dos
avisos de "alto", ~20% se confirmam). Os demais 47 bairros ficam **"indisponível"** até acumularem ciclos.
Cada análise nova importada melhora o modelo. Hiperparâmetros (árvores rasas, folhas grandes) foram escolhidos
olhando a própria validação, então a nota é um pouco otimista.

## Base sintética e troca de base

Para ter mais volume (testes, telas e treino do modelo) existe uma **base sintética**, separada da real:

```bash
cd backend
python scripts/gerar_base_sintetica.py            # lê ovitrampas.db, grava ovitrampas_sintetico.db
python scripts/gerar_base_sintetica.py --forcar   # recria; --semente N dá outra rodada (mesma semente = mesmo resultado)
```

- **O que faz:** copia o banco real e completa os ciclos que faltam dos bairros "curtos" (47 dos 53) seguindo o
  padrão dos 6 bairros completos: nível por armadilha, sazonalidade por mês, o fator comum da cidade em cada
  ciclo (o REAL de cada ciclo), ruído próprio com memória (AR(1)), dispersão entre armadilhas e fração coletada.
  O ciclo real mais recente de cada bairro é mantido; o passado é gerado "para trás" a partir dele.
- **O banco real não é alterado** (cópia pela API de backup do SQLite, aberta só para leitura). Linhas inventadas
  ficam marcadas em `coletas_sinteticas`; `meta_base` guarda semente e parâmetros. Usuários, sessões e auditoria
  **não** são copiados.
- **Troca na tela:** só o **admin** vê o seletor "Base de dados" (faixa no topo, funciona no celular). Com a
  sintética ativa a faixa fica laranja e avisa. A escolha vale só para aquela sessão e todo login começa na real.
  Usuários, sessões e a **auditoria ficam sempre no banco real**, mesmo para ações feitas na sintética.
- **Leia os números com cuidado:** dado sintético não é informação nova sobre o mundo, só repete a estrutura que
  já existia em mais bairros. A nota do modelo nessa base mede o quanto ele reaprende o gerador, e não o quanto ele
  prevê a realidade (a tela do modelo avisa isso). Mais linhas não tornam o modelo mais preditivo: o padrão copiado
  tem pouca memória entre ciclos.
- `OVITRAMPAS_DB_SINTETICO_URL` muda o caminho da base sintética.
- **Pelo celular:** com o servidor aberto à rede (`python -m uvicorn main:app --host 0.0.0.0 --port 8000`) o
  celular na mesma rede acessa `http://IP-DO-PC:8000`. É HTTP puro: use só em rede de confiança e, fora dela, com
  HTTPS (`deploy/Caddyfile.exemplo`).

## Dashboard (frontend)

`frontend/` é HTML + `app.css` + `app.js` (e `login.html`/`login.js`), sem build/framework/dev
server -- montado como estático pelo próprio FastAPI (`main.py`, via
`StaticFiles`), então **um único `uvicorn main:app` já serve API + tela**. O JS e o CSS ficam
em arquivos separados (não inline) de propósito: é o que permite uma CSP sem `unsafe-inline`.
Decisão consistente com a skill do projeto (web responsivo único, sem
apps/servidores separados, prazo de 1 mês).

Mostra as telas que provam o fluxo no pitch (app mobile, navegação por abas):
- **Registrar Coleta** -- digitação manual da contagem de ovos por armadilha e
  ciclo (`POST /coleta/registros`), que é o item "app/tela de coleta" do MVP.
- **Central de Alertas** -- filtra por distrito, deixa marcar
  novo/visto/em_acao/resolvido (chama `POST /previsao/alertas/{id}/status`).
  Alertas resolvidos saem da lista, como o supervisor espera.
- **Risco por Bairro** -- último cálculo do modelo, com o nível de risco em
  destaque (`GET /dashboard/risco-por-bairro`).
- **Mapa** -- bairros do Recife coloridos por risco ou por contagem de um ciclo
  (`GET /dashboard/contagem-por-bairro`), com hachura pra "indisponível" (tem
  dado, falta histórico) distinta de "fora da base atual".
- **Indicadores** -- página voltada a gestor/tomador de decisão: KPIs de
  cobertura e risco, tendência de ovos por ciclo por distrito
  (`GET /dashboard/serie-historica`), comparação entre distritos e ranking de
  bairros no ciclo mais recente (reaproveita `contagem-por-bairro`), e alertas
  por status ao longo do tempo (`GET /dashboard/central-de-alertas?incluir_resolvidos=true`).

Pra mostrar nome de bairro/distrito em vez de só ID, foram adicionados
`GET /coleta/distritos` e `GET /coleta/armadilhas` e reaproveitados
`GET /coleta/bairros` e `GET /coleta/ciclos` -- o frontend junta os nomes no
cliente; nenhuma tabela nova, nenhum módulo passou a escrever fora do que já
escrevia.

As leituras de risco/alertas vivem só em `dashboard/` (é o módulo que agrega
dado pra tela); `previsao/` expõe apenas as ações (`POST /previsao/recalcular` e
`POST /previsao/alertas/{id}/status`).

## Testes

```bash
pytest      # dentro de backend/, com o venv ativado
```

`tests/test_previsao_service.py` cobre os casos de borda do modelo (histórico
insuficiente, média histórica zero, razão exatamente nos limiares) usando um
SQLite em memória -- não toca o `ovitrampas.db` de dev.

## Decisões tomadas nesta sessão (e por quê)

**"Modelo preditivo" = Random Forest treinado com a base de ovos (antes era uma regra estatística).**
A regra original (contagem ÷ média dos últimos `JANELA_HISTORICO_CICLOS` ciclos, limiares em
`shared/config.py`) foi substituída por um modelo de ML (ver a seção "Machine learning"). Os mesmos limiares
continuam definindo o que é "alto" e "médio" (o gabarito que o modelo aprende) e `MIN_CICLOS_HISTORICO` ciclos
continua sendo o histórico mínimo (senão "indisponível": nunca inventa risco sem base). A regra antiga ficou só
como informação na tela e como "nível observado" no histórico do bairro. Cruzar com clima segue como próximo passo.

**Canal de alerta = só dentro do app (central de alertas no dashboard), sem
WhatsApp/e-mail.** Decisão do Guila nesta sessão, dado o prazo de 1 mês: WhatsApp
via API oficial da Meta exige aprovação de negócio (não cabe no prazo); e-mail
via webhook e WhatsApp via sandbox de teste (Twilio) ficam documentados como
extra caso sobre tempo -- a central de alertas já entrega o essencial: o
supervisor de distrito abre o dashboard e vê o que precisa de atenção.

**"Setor" do pedido original = tratado como bairro**, e alertas são agrupados
por **Distrito Sanitário** (`distrito_id` em `Bairro`) porque foi assim que o
pedido descreveu quem recebe o alerta ("supervisores de distrito"). Os nomes de
distrito no seed são placeholder -- ninguém confirmou os nomes oficiais dos
Distritos Sanitários do Recife nesta sessão. Ajustar `db/seed.py` (e, mais pra
frente, a carga de dado real) com a divisão real assim que o grupo tiver isso
com a GEVACZ.

**Sem dado histórico real ainda.** Por pedido do Guila, o esqueleto inteiro foi
construído primeiro, com `db/seed.py` gerando dado sintético plausível (incluindo
dois bairros com pico simulado no ciclo atual, só pra já dar pra ver um alerta
disparando na demo). Trocar por dado real é só popular as MESMAS tabelas de
`coleta/models.py` -- nada em `previsao/` ou `dashboard/` muda.

**Scheduler in-process (APScheduler), sem fila de mensagens.** Roda toda
segunda 06h dentro do próprio processo do backend -- consistente com a decisão
arquitetural já tomada pro MVP (monólito, IA síncrona, sem infra de mensageria).
Pra demo/pitch, use `POST /previsao/recalcular` em vez de esperar uma semana.

## Pendências / próximos passos

- [x] Rodar e validar o esqueleto de ponta a ponta (seed -> recalcular ->
      central de alertas) -- feito no Windows/venv local, ver histórico do repo.
- [x] Testes básicos de `previsao/service.py` (histórico insuficiente, média
      zero, limiares exatos) -- `tests/test_previsao_service.py`.
- [x] Tela de dashboard consumindo `central-de-alertas` e `risco-por-bairro`
      -- `frontend/index.html`, montada pelo próprio `main.py`.
- [x] Tela de coleta (digitação manual da contagem por armadilha/ciclo) --
      último item do MVP que só existia como endpoint, sem tela.
- [x] Plugar dado real de ovitrampas assim que a Secretaria disponibilizou
      (2026-09) -- `db.seed_real`, ver seção acima. Cobertura ainda parcial
      (histórico só no Distrito I; os outros 7 têm 1 ciclo só, por enquanto).
- [ ] Confirmar com o grupo/GEVACZ os nomes reais dos Distritos Sanitários
      (hoje `db.seed_real` usa "Distrito Sanitário N", N=1 a 8, porque as
      planilhas só trazem o número, não o nome oficial de cada um).
- [ ] Pedir mais ciclos de histórico dos Distritos II a VIII pra GEVACZ --
      sem isso o risco desses bairros continua "indisponível" (nunca
      "inventa" risco sem base, é o comportamento esperado, só falta dado).
- [ ] Calibrar `LIMIAR_RISCO_MEDIO` / `LIMIAR_RISCO_ALTO` / `JANELA_HISTORICO_CICLOS`
      com alguém da vigilância em saúde, quando houver dado real pra validar.
- [ ] Se sobrar tempo: e-mail via webhook (ex. Resend/SendGrid) como canal
      adicional de alerta, além da central no dashboard.
- [ ] Visão computacional (`leitura/`) -- extra, retomar só depois do essencial
      pronto.

**Reenviar uma coleta corrige, não soma.** `registrar_coleta` grava uma linha por
armadilha/ciclo: mandar a mesma armadilha e ciclo de novo atualiza a contagem em
vez de inserir outra linha. Sem isso, um duplo clique na tela de coleta inflaria
o total do bairro naquele ciclo e o risco calculado sairia errado.

**Nota de correção nesta sessão:** `previsao/service.py` criava um alerta novo
toda vez que `/previsao/recalcular` rodava e o bairro seguia em risco alto --
rodar o botão "Recalcular agora" três vezes gerava três alertas idênticos pro
mesmo bairro/ciclo. Corrigido com uma checagem de existência (`bairro_id` +
`ciclo_id`) antes de inserir; coberto por
`test_recalcular_o_mesmo_ciclo_varias_vezes_nao_duplica_alerta`.
