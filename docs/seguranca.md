# Segurança — controles, evidências e limitações

> Plataforma de Monitoramento de Ovitrampas (Projeto 6). Este documento diz **o que está
> implementado**, **onde está no código**, **qual teste prova** e — igualmente importante —
> **o que ainda NÃO está coberto**. Não é uma certificação: não houve teste de intrusão nem
> auditoria externa.

## 1. Visão geral

O sistema trata **dado de saúde pública** (contagem de ovos de *Aedes aegypti* por bairro) e
**dado pessoal mínimo** (login/nome de quem usa o sistema, IP). Antes desta etapa, qualquer
pessoa com o endereço podia ler tudo, alterar alertas, registrar coletas e disparar cálculos.
Agora:

```
Navegador ──HTTPS (proxy)──► FastAPI
                              ├─ middleware: limite de corpo, cabeçalhos de segurança (CSP…)
                              ├─ seguranca/  login, sessão, perfis, CSRF, auditoria, limitadores
                              ├─ coleta/ previsao/ dashboard/   (toda rota exige permissão)
                              └─ SQLAlchemy ─► ovitrampas.db  (o MESMO banco de sempre)
```

O banco **é o de sempre**: as tabelas novas (`usuarios`, `sessoes`, `auditoria`) são
*acrescentadas* e nenhuma tabela de dado foi alterada (só ganhou um índice de integridade em
`coletas`). `OVITRAMPAS_DB_URL` permite trocar de banco (ex.: PostgreSQL) sem mexer no código.

## 2. Perfis e permissões (RBAC, mínimo privilégio)

Matriz em um único lugar: [`backend/seguranca/permissoes.py`](../backend/seguranca/permissoes.py).

| Permissão | admin | analista | supervisor | agente | gestor |
|---|:-:|:-:|:-:|:-:|:-:|
| `ler` (painéis, mapa, indicadores) | ✔ | ✔ | ✔ | ✔ | ✔ |
| `coleta:registrar` | ✔ | ✔ | | ✔ | |
| `ciclo:criar`, `coleta:importar`, `risco:recalcular` | ✔ | ✔ | | | |
| `alerta:gerir` (só do próprio distrito, se tiver um) | ✔ | | ✔ | | |
| `usuarios:gerir`, `auditoria:ver` | ✔ | | | | |

Perfil desconhecido ⇒ **nenhuma** permissão (nunca "tudo"). Supervisor com distrito só vê e
altera alertas dele — o filtro é do servidor, mexer no parâmetro da URL não adianta.

## 3. Controles implementados

### 3.1 OWASP Top 10 (2021)

| Risco | Controle | Onde | Evidência (testes) |
|---|---|---|---|
| **A01 Quebra de controle de acesso** | Toda rota de dado exige sessão + permissão (`exige(...)`); escopo por distrito; negações auditadas | `seguranca/deps.py`, `permissoes.py`, routers | `test_seguranca_acesso.py`: 20 rotas × sem login (401) e 20 rotas × 5 perfis (matriz), escopo de supervisor |
| **A02 Falhas criptográficas** | Senha com **Argon2id**; token de sessão aleatório de 256 bits, **só o SHA-256 vai ao banco**; cookie `Secure`+HSTS sob HTTPS | `seguranca/service.py`, `config.py` | `test_seguranca_autenticacao.py` (hash Argon2id, sal, só hash do token no banco) |
| **A03 Injeção** | ORM com parâmetros (sem SQL montado por texto); validação estrita de entrada (Pydantic `extra="forbid"`, faixas, regex); saída do frontend sempre escapada (`esc`/`textContent`); sem `eval`/`innerHTML` com dado cru | `*/schemas.py`, `frontend/app.js` | `test_seguranca_http.py`: SQL, fórmula (`=cmd…`), `<script>`, campo extra, faixa; teste que varre o JS por `eval`/`document.write` |
| **A04 Design inseguro** | Importação em duas etapas (simula → confirma), **tudo ou nada**; unicidade (armadilha, ciclo) **no banco**; ordem cronológica de ciclos; senha temporária obriga troca | `coleta/importacao.py`, `shared/ajustes_schema.py` | `test_importacao.py` (tudo-ou-nada, ordem, duplicata, índice único) |
| **A05 Configuração insegura** | Padrões restritivos (secure by default); **Swagger/OpenAPI fechados** por padrão; **sem usuário/senha padrão** (1º admin por CLI); cabeçalhos de segurança + **CSP sem `unsafe-inline` em script**; sem CORS (mesma origem) | `main.py`, `seguranca/middleware.py` | `test_seguranca_http.py` (cabeçalhos, CSP, `/docs` 404, HTML sem script/estilo/handler inline) |
| **A06 Componentes vulneráveis** | Dependências mínimas e atuais; `pip-audit` sem vulnerabilidades (§5); parser XML endurecido (`defusedxml`) | `requirements.txt` | execução do `pip-audit` em §5 |
| **A07 Falhas de identificação/autenticação** | Mensagem de erro **idêntica** (usuário inexistente × senha errada), tempo de resposta igualado; bloqueio de conta (5 falhas → 15 min); limite de 10 tentativas/5 min por IP; política de senha (≥10, sem lista comum, sem o login); sessão com expiração **ociosa (30 min) e absoluta (8 h)**; logout e troca de senha **revogam** sessões; cookie `HttpOnly`+`SameSite=Strict` | `seguranca/service.py`, `router.py` | `test_seguranca_autenticacao.py` (36 casos: enumeração, bloqueio, expiração, revogação, cookie, CLI) |
| **A08 Falhas de integridade** | **CSRF**: cabeçalho `X-CSRF-Token` por sessão + checagem de `Origin` em toda escrita; unicidade no banco; upload validado (extensão **e** conteúdo, limites de tamanho/linhas, zip-bomb) | `seguranca/deps.py`, `coleta/importacao.py` | `test_seguranca_acesso.py` (CSRF), `test_importacao.py` (zip-bomb, XXE, limites) |
| **A09 Falhas de log/monitoramento** | **Trilha de auditoria** (quem, o quê, quando, IP, sucesso): logins (ok/falha/bloqueio), negações de acesso, usuários, coletas, ciclos, importações (com SHA-256 do arquivo), recálculos, alertas. Nunca grava senha/token; só leitura via API | `seguranca/service.py::registrar_auditoria`, rota `/auditoria` | `test_seguranca_autenticacao.py` (auditoria sem senha), `test_seguranca_acesso.py` |
| **A10 SSRF** | Não se aplica: o servidor não faz requisição a URL informada por usuário | — | — |

### 3.2 Defesas específicas da importação de planilhas

Upload é a maior superfície nova. Controles em `coleta/importacao.py`: extensão **e** magic bytes
(`.xlsx` precisa ser zip válido; CSV não pode ter byte nulo); limite de 5 MB (também no
`Content-Length`, antes de ler o corpo) e de 20 000 linhas; limite de descompactação do `.xlsx`
(zip-bomb); `defusedxml` bloqueia entidades XML (XXE/billion-laughs) → vira erro 422, nunca 500;
fórmulas **não são avaliadas** (`data_only`); código de armadilha só `[A-Z0-9_ -.]` começando por
alfanumérico (barra `=`, `+`, `@`); nome de bairro com conjunto restrito; **o arquivo não é
guardado** (só SHA-256 + contagens na auditoria); nome do arquivo reduzido a `basename`.

### 3.3 Frontend

JS e CSS em arquivos externos ⇒ CSP `script-src 'self'` e `style-src 'self'` (só `style-src-attr
'unsafe-inline'` para os `style=""` gerados pelo JS). `frame-ancestors 'none'` (sem clickjacking),
`base-uri 'none'`, `object-src 'none'`. Token CSRF só em memória (nunca em `localStorage`); o cookie
de sessão não é legível por JavaScript. A tela só aparece depois de `/auth/me` confirmar a sessão.

## 3.4 Camadas adicionais (criptografia, esteganografia, step-up, integridade)

| Requisito | O que foi implementado | Onde |
|---|---|---|
| **Criptografia de senhas** | Argon2id (sal por senha, custo da RFC 9106); a senha nunca é guardada nem logada | `seguranca/service.py` |
| **Criptografia em repouso (campos)** | Nome, IP e navegador vão **cifrados** para o banco (Fernet: AES-128-CBC + HMAC-SHA256), de forma transparente (`TextoCifrado`); valor antigo em claro é cifrado na subida | `seguranca/cripto.py` |
| **Gestão de chaves** | Uma chave-mestra → **subchaves por finalidade** (HKDF-SHA256: campos, auditoria, esteganografia); **rotação** sem perda de dado (`python -m seguranca.rotacionar_chaves`) | `cripto.py`, `rotacionar_chaves.py` |
| **Criptografia de segredos MFA** | Segredo TOTP cifrado no banco; códigos de recuperação só como hash SHA-256 | `seguranca/mfa.py` |
| **Backup cifrado** | Fernet sobre cópia consistente do SQLite | `scripts/backup_cifrado.py` |
| **Criptografia em trânsito** | HTTPS via proxy (cookie `Secure`, HSTS) | `deploy/Caddyfile.exemplo` |
| **Esteganografia** | **Marca d'água invisível** (LSB com ordem secreta) no relatório PNG exportado: quem exportou, quando e de qual base, **cifrado e autenticado**; o admin lê a marca de um arquivo vazado | `seguranca/estego.py`, `dashboard/relatorio.py` |
| **MFA** | TOTP (RFC 6238) obrigatório para todos + códigos de recuperação + anti-replay + bloqueio por falhas | `seguranca/mfa.py` |
| **Step-up (reautenticação)** | Ações críticas (criar/alterar usuário, redefinir senha/MFA, desbloquear) exigem o código do app confirmado há ≤ 10 min | `deps.exige_recente` |
| **Controle de acesso** | RBAC com 5 perfis conferido no servidor em cada rota; escopo por distrito; só admin troca de base; falha pro lado seguro | `seguranca/permissoes.py`, `deps.py` |
| **Integridade da auditoria** | Cadeia de **HMAC-SHA256**: cada registro amarra o anterior; editar/apagar uma linha quebra a cadeia e a verificação aponta onde | `service.verificar_trilha`, aba Admin |
| **Isolamento** | Usuários, sessões e auditoria sempre no banco real, mesmo quando a sessão usa a base sintética | `shared/database.py` |

**Limites honestos desta rodada**
* **Esteganografia:** a marca só sobrevive a PNG sem perdas; JPEG, redimensionar, recortar ou tirar print a destroem. Detecta cópia do arquivo exportado, não foto da tela. É rastreio, não proteção: quem sabe dela pode regravar a imagem.
* **Cadeia de auditoria:** apagar só as **últimas** linhas não quebra a cadeia (guarde `ultimo_hash` fora do servidor), e quem tem a chave-mestra consegue refazê-la.
* **Chave-mestra:** perdê-la torna ilegíveis os campos cifrados e os segredos de MFA. Guarde-a (e a cópia) fora do servidor; ela é o ativo mais sensível do sistema.
* **Campos cifrados:** os demais dados (contagens de ovos, bairros) seguem em claro no SQLite; para cifrar o arquivo inteiro, use disco cifrado (BitLocker) ou PostgreSQL com TDE.

## 4. LGPD (Lei 13.709/2018)

**Inventário de dado pessoal** (o sistema de ovitrampas em si trata dado *ambiental*, não de pessoas):

| Dado | Onde | Finalidade | Base legal (a confirmar com o encarregado) |
|---|---|---|---|
| login, nome | `usuarios` | autenticar e atribuir responsabilidade | execução de política pública / legítimo interesse |
| IP, navegador, horários | `sessoes`, `auditoria` | segurança e rastreabilidade | segurança (art. 6º, VII e VIII) |
| nome/matrícula de agentes, endereço do imóvel | **nas planilhas do cliente — NÃO são importados** | — | minimização (art. 6º, III) |

Boas práticas aplicadas: **minimização** (o importador só lê as colunas necessárias e descarta o
resto); **segurança** (§3); **prestação de contas** (auditoria); **sem terceiros** (nenhum dado vai
a serviço externo, nem fonte/CDN no frontend). **Pendente** (decisão institucional, não de código):
nomear o encarregado (DPO), registrar a base legal, elaborar o RIPD, aviso de privacidade na tela
de login, **política de retenção** da auditoria/sessões e procedimento para atender direitos do
titular (acesso/correção/eliminação de `usuarios`).

## 5. Evidências (reproduzíveis)

```bash
cd backend
python -m pytest -q                     # 408 testes (acesso, autenticação, MFA, criptografia, esteganografia, auditoria, HTTP, importação, modelo de risco)
pip install bandit pip-audit
python -m bandit -r . -x ./.venv,./tests   # 0 médio/alto; 2 "baixo" = random() do gerador de dado SINTÉTICO (db/seed.py)
python -m pip_audit                        # "No known vulnerabilities found" (ambiente do venv)
```

## 6. Operação

- **Primeiro admin:** `python -m seguranca.criar_usuario --username … --nome "…" --papel admin`.
- **HTTPS é obrigatório em produção** e é feito **na frente** (proxy reverso: Nginx/Caddy/ALB).
  Com ele, suba com `OVITRAMPAS_HTTPS=1` (cookie `Secure` + HSTS) e, se o proxy for seu,
  `OVITRAMPAS_TRUST_PROXY=1` (o proxy **precisa sobrescrever** `X-Forwarded-For`; senão o cliente forja o IP).
- **Backup:** o banco é um arquivo (`ovitrampas.db`); copie-o com o servidor parado, ou migre para
  PostgreSQL via `OVITRAMPAS_DB_URL`.
- **Perda de acesso:** o admin redefine a senha de qualquer pessoa (aba Admin). Se **todos** os admins
  perderem acesso, crie outro pela linha de comando (precisa de acesso ao servidor).
- **Conta bloqueada** por tentativas: expira sozinha em 15 min, ou o admin desbloqueia.
- **Verificação em duas etapas (obrigatória para todos):** depois da senha, a pessoa informa um código
  TOTP (RFC 6238; Google/Microsoft Authenticator, Authy…). No 1º acesso o sistema mostra um QR code e
  8 **códigos de recuperação** de uso único (só o hash fica guardado). A senha sozinha abre apenas uma
  *pré-sessão* de 10 min que não acessa nenhum dado; ao concluir a 2ª etapa o token de sessão é trocado
  (contra fixação de sessão). Um código TOTP não vale duas vezes (anti-replay); código errado conta no
  mesmo bloqueio da senha (5 falhas → 15 min) e há limite de 10 tentativas/5 min por usuário.
  O segredo TOTP fica **cifrado** (Fernet) no banco; a chave vem de `OVITRAMPAS_MFA_KEY`
  (`python -m seguranca.mfa --gerar-chave`) ou do arquivo `backend/segredos/mfa.key`, criado sozinho
  (fora do git). **Guarde essa chave junto dos backups: sem ela ninguém passa na 2ª etapa.**
  Perdeu celular **e** códigos? O admin usa "Redefinir 2 etapas" (aba Admin) e a pessoa cadastra de novo.
- **Backup cifrado:** `python scripts/backup_cifrado.py` (chave em `OVITRAMPAS_BACKUP_KEY`; restaura com
  `--restaurar … --saida …`). Guarde a chave fora do servidor.
- **HTTPS:** exemplo pronto em `deploy/Caddyfile.exemplo` (certificado automático).

## 7. Limitações conhecidas e próximos passos

Ser claro sobre o que **não** está feito:

| Limitação | Impacto | Caminho |
|---|---|---|
| Limitador de taxa **no banco** (resolvido), mas cada tentativa é uma escrita | em carga muito alta o SQLite vira gargalo | Redis ou limite no gateway/WAF |
| **MFA só por TOTP** (resolvido p/ todos); sem WebAuthn/chave física | quem clona o app/segredo ou for enganado por phishing em tempo real ainda entra | WebAuthn/passkeys |
| Cadastro do MFA no 1º acesso confia na senha | quem souber a senha de uma conta que ainda NÃO cadastrou o app pode cadastrar o dele primeiro | o admin avisa e confere o primeiro acesso; ou cadastro assistido |
| **Sem TLS dentro do app** | depende do proxy | ver §6 e `deploy/Caddyfile.exemplo` |
| Trilha de auditoria **não é à prova de adulteração** | quem administra o banco pode editá-la (a API só permite ler) | enviar a log externo/imutável (SIEM/WORM), hash encadeado |
| **Sem política de retenção** automática | `auditoria` e `sessoes` crescem | job de expurgo conforme prazo definido pelo encarregado |
| SQLite: **sem criptografia em repouso** (só os segredos TOTP vão cifrados; **backups** têm script cifrado) | arquivo do banco legível por quem acessa o disco | BitLocker/volume cifrado ou PostgreSQL com TDE |
| Leituras (GET) **sem limite de taxa** | scraping por usuário autenticado | limite por usuário no gateway |
| Upload **sem antivírus** | planilha é só lida como dado, nunca executada | ClamAV se vier a aceitar outros formatos |
| `style-src-attr 'unsafe-inline'` | os `style=""` gerados pelo JS (largura de barras) | trocar por classes/`setProperty` e remover |
| Sem **teste de intrusão** nem revisão externa | só testes automatizados e análise estática | pentest antes de produção real |
| Admin troca perfil/desativa por tela, sem "dupla aprovação" | abuso de privilégio de um admin | quatro olhos para ações críticas |
| Recuperação de senha só **por admin** (sem e-mail) | depende de pessoa | fluxo por e-mail quando houver canal institucional |

## 8. Mapa para ISO/IEC 27001:2022 (Anexo A) — controles tocados

A.5.15 controle de acesso (§2) · A.5.16/A.5.18 gestão de identidade e direitos de acesso (aba Admin,
revogação de sessões ao mudar perfil) · A.5.17 informação de autenticação (Argon2id, política de senha,
senha temporária de uso único) · A.8.2/A.8.3 acesso privilegiado e restrição de acesso à informação
(`admin`, escopo por distrito) · A.8.5 autenticação segura (bloqueio, expiração, CSRF) · A.8.15 registros
(auditoria) · A.8.24 criptografia (Argon2id, SHA-256, cookie `Secure`) · A.8.25/A.8.28 desenvolvimento
seguro e codificação segura (validação de entrada, testes, Bandit, pip-audit) · A.8.9 gestão de
configuração (padrões seguros e variáveis de ambiente documentadas). **Não cobertos:** A.5.24–A.5.28
(gestão de incidentes), A.5.30 (continuidade), A.7 (físicos), A.8.13 (backup automatizado), A.8.16
(monitoramento ativo/alertas de segurança).
