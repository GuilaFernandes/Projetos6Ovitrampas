# Plataforma de Monitoramento de Ovitrampas — como funciona

Texto de apoio ao vídeo `demonstracao.mp4`. O vídeo foi gravado num **banco de demonstração** (cópia dos dados
históricos reais, 27 ciclos de 2020–2021, mais uma análise de teste de janeiro/2022 criada na gravação), com dois
usuários de teste. Nada do banco real foi alterado.

## 1. O que o vídeo mostra

**Parte 1 — o cadastrador (perfil "analista") abre uma nova análise**

1. **Login em duas etapas.** Usuário e senha; depois, no primeiro acesso, cadastro do app autenticador (QR code)
   e entrega de 8 códigos de recuperação.
2. **Novo ciclo.** Abre um ciclo de 15 dias (o sistema sugere o número seguinte). Antes, só era possível mudar ciclos
   antigos; agora a análise nova entra como um ciclo novo, sem mexer nos anteriores.
3. **Registro manual de uma coleta.** Escolhe bairro, armadilha e ciclo, e informa os ovos contados.
4. **Importação de planilha** (`.csv`/`.xlsx`, mesmo layout das planilhas "ContagemOvos" da GEVACZ). O sistema
   **simula primeiro** e mostra o que aconteceria; só grava depois da confirmação, e **se qualquer linha tiver erro,
   nada entra**.
5. Ao gravar, o **risco de todos os bairros é recalculado** na hora e os alertas são atualizados.

**Parte 2 — o gestor consulta (perfil "gestor", somente leitura)**

6. Entra com a mesma verificação em duas etapas. Não vê as abas **Coleta** e **Admin**.
7. **Alertas:** bairros em risco alto no ciclo mais recente.
8. **Risco por bairro:** busca e filtro por nível.
9. **Mapa:** cor de cada bairro pelo risco; clicar mostra os números.
10. **Indicadores → histórico do bairro:** o gestor escolhe um bairro e vê total de ovos por ciclo com média
    histórica e faixas de risco, média por armadilha, risco ciclo a ciclo e a tabela com os números. Abaixo, a visão
    da cidade (tendência por distrito, risco empilhado, ranking).

Na história da demonstração, a análise nova traz um bairro com contagens muito acima do seu histórico (Santo Amaro);
por isso ele passa a aparecer como alerta para o gestor.

**Limite dos dados reais:** dos 53 bairros, só 6 (Santo Amaro, Recife, Cabanga, Santo Antônio, Coelhos e Paissandu)
têm histórico em todos os 27 ciclos; os demais só foram coletados por completo no último ciclo (27). Por isso a
maioria aparece como "Indisponível" no risco: é a regra funcionando (sem 3 ciclos de base, não há risco confiável),
e a cobertura melhora a cada análise nova importada.

## 2. Como o risco é calculado (machine learning)

O nível de risco (baixo, médio, alto) e os alertas vêm de um **Random Forest** treinado com a base de ovos do
próprio sistema. Para cada bairro ele olha só o passado e prevê como o **próximo ciclo** deve ficar:

- **Entradas:** totais dos 3 últimos ciclos, tendência (subindo ou descendo), quanto o último ciclo está acima
  da média do bairro, média dos 6 últimos ciclos e o mês do ano.
- **O que significa "alto":** mais de 1,5 vez a média dos 6 ciclos anteriores do bairro (médio: mais de 1,0 vez).
  Esses limiares definem o "gabarito" que o modelo aprende a prever.
- **Saída:** o nível previsto e a "chance de risco alto" (fração das 300 árvores que votaram em alto).
- **Nunca inventa risco sem base:** bairro com menos de 3 ciclos de histórico fica "indisponível".
- **Treino e validação:** treina em memória, rápido e sempre com o mesmo resultado. A validação é **temporal**
  (walk-forward): em cada um dos últimos ciclos treina só com os anteriores e prevê aquele, sem olhar o futuro.

Contagem, média e razão continuam na tela como informação; o histórico do bairro mostra "como cada ciclo ficou".

**Limite dos dados reais (medido e mostrado na tela):** só 6 dos 53 bairros (Santo Amaro, Recife, Cabanga,
Santo Antônio, Coelhos e Paissandu) têm histórico nos 27 ciclos, ou seja, cerca de 144 exemplos. Nessa base o
modelo prevê só um pouco acima do acaso: AUC ≈ 0,65, acerto de ~24% nos 3 níveis e ~20% dos avisos de "alto" se
confirmam; ele avisa ~60% dos riscos altos reais. Os outros 47 bairros aparecem como "Indisponível". É um
resultado honesto de uma base pequena: cada análise nova importada melhora o modelo.

## 3. Machine learning: o que foi feito

### 3.1 Dentro do aplicativo
É o modelo da seção 2: Random Forest com a base de ovos do sistema, que decide o nível de risco e os alertas.
A tela **Índices → "Modelo de risco (machine learning)"** mostra de quantos exemplos ele aprendeu, a qualidade
medida com validação temporal, os avisos sobre poucos dados e quais variáveis mais pesam na decisão.

### 3.2 Por que Random Forest, e os cuidados
- Várias árvores de decisão votando: lida bem com poucas variáveis correlacionadas e dá a "chance" pela votação.
- **Sem vazamento de dados:** as entradas só usam ciclos anteriores ao que se quer prever (há teste automático).
- **Validação por tempo, nunca aleatória:** misturar passado e futuro inflaria a nota.
- **Árvores rasas e folhas grandes:** numa base pequena, árvores profundas decoram o ruído.
- **Sem arquivo de modelo (pickle):** abrir um pickle adulterado executa código; treinar a partir dos dados evita isso.
- **Honestidade:** as métricas ruins aparecem na tela com avisos; os parâmetros foram escolhidos olhando a própria
  validação, então a nota é um pouco otimista.

### 3.3 Trabalho anterior (outro repositório)
Antes, no projeto de ML da disciplina, um estudo semelhante usou casos notificados de arboviroses (Random Forest
final, AUC ≈ 0,80). Aquela base não faz parte deste sistema; o modelo daqui usa só os dados de ovitrampas.

## 4. Segurança da informação

| Camada | O que foi feito | Por quê |
|---|---|---|
| **Autenticação** | Senha com **Argon2id**; política de senha (comprimento > complexidade); mensagem de erro igual para usuário inexistente e senha errada; bloqueio de conta (5 falhas → 15 min); limite de tentativas por IP | Impedir força bruta e enumeração de usuários |
| **2ª etapa (MFA) obrigatória** | Código TOTP (RFC 6238) de app autenticador para **todos**; segredo guardado **cifrado**; código vale uma vez (anti-replay); 8 códigos de recuperação (só o hash fica guardado) | Senha vazada sozinha não dá acesso |
| **Sessão** | Token aleatório de 256 bits em cookie `HttpOnly` + `SameSite=Strict`; no banco só o SHA-256 do token; expira por inatividade (30 min) e por tempo absoluto (8 h); token trocado ao concluir a 2ª etapa | Roubo/fixação de sessão |
| **Autorização (RBAC)** | 5 perfis (admin, analista, supervisor, agente, gestor) com **mínimo privilégio**, conferidos **no servidor em cada rota**; supervisor restrito ao seu distrito | O que a tela esconde é conveniência; a barreira real é o servidor |
| **Web** | Proteção CSRF (token + checagem de origem); CSP sem script inline; cabeçalhos de segurança; Swagger desligado por padrão | Mitigar XSS, CSRF e exposição do mapa da API |
| **Entradas** | Validação estrita (campos desconhecidos são recusados, limites de tamanho/faixa); SQL só via ORM | Injeção e dados malformados |
| **Upload** | Confere o tipo real do arquivo, tamanho, nº de linhas, "zip bomb", XML malicioso (XXE); valida célula a célula; o arquivo **não é guardado** (só hash e contagens na auditoria) | Planilha é entrada não confiável |
| **Auditoria** | Trilha append-only: quem, o quê, quando e de que IP; nunca registra senha, token ou código | Rastreabilidade (LGPD art. 37, ISO 27001 A.8.15) |
| **Dados** | Backup cifrado (script), HTTPS via proxy (exemplo pronto), limitador de tentativas persistido no banco | Confidencialidade e resistência a reinício |

Evidências: **319 testes automatizados** (incluindo uma matriz de rotas × perfis e os vetores oficiais do TOTP),
análise estática (Bandit) sem achados médios/altos e verificação de dependências (pip-audit) limpa.
**O que não está coberto:** MFA por chave física/passkey, criptografia do arquivo do banco em repouso, teste de
intrusão profissional e as decisões institucionais da LGPD (encarregado, base legal, retenção). Tudo detalhado em
`docs/seguranca.md`.

## 5. Arquitetura

```
 Navegador (HTML + CSS + JS puro, sem build)
   login.html/login.js      index.html/app.js/app.css
            │  HTTPS (proxy) · cookie HttpOnly · token CSRF
            ▼
 FastAPI (Python)  ── middlewares: limite de corpo, cabeçalhos/CSP
   ├─ seguranca/  login, MFA, sessões, RBAC, auditoria, usuários
   ├─ coleta/     distritos, bairros, armadilhas, ciclos, coletas, importação
   ├─ ml/         Random Forest de risco (treino e validação temporal)
   ├─ previsao/   nível de risco e alertas (+ agendador semanal APScheduler)
   └─ dashboard/  consultas agregadas para as telas (risco, mapa, séries, indicadores)
            │  SQLAlchemy
            ▼
 SQLite (ovitrampas.db)  — mesmo banco de sempre; só foram ACRESCENTADAS tabelas/colunas
```

- **Módulos por responsabilidade.** Cada pasta tem modelos, regras (`service`) e rotas (`router`). As regras ficam
  fora das rotas: a mesma função de risco serve ao cálculo, ao histórico e aos testes.
- **Sem dependência de build no frontend.** O FastAPI serve os arquivos estáticos; os dados só saem pelas rotas
  autenticadas.
- **Evolução sem quebrar o legado.** O banco antigo é reaproveitado: ao iniciar, o sistema cria só o que falta
  (tabelas de segurança, colunas do MFA, índice único de coleta por armadilha/ciclo). Há backup antes de cada
  mudança estrutural.
- **Fluxo de uma análise nova:** planilha → validação → simulação → confirmação → gravação (tudo ou nada) →
  recálculo do risco → alertas → telas do gestor. Cada passo sensível gera um registro de auditoria.
- **Para crescer:** trocar SQLite por PostgreSQL (`OVITRAMPAS_DB_URL`), mover limites de taxa para Redis, cruzar
  com outras fontes (casos notificados, clima) quando houver dados.
