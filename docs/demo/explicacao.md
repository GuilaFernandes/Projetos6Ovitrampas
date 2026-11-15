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

## 2. Como o risco é calculado

Para cada bairro, no seu ciclo mais recente com coleta:

```
razão = ovos no ciclo atual ÷ média dos (até 6) ciclos anteriores do mesmo bairro
razão > 1,5  → risco alto (abre alerta)
razão > 1,0  → risco médio
caso contrário → risco baixo
menos de 3 ciclos anteriores → "indisponível" (o sistema não inventa risco sem base)
```

Uma só função (`previsao/service.py::avaliar_risco`) faz esse cálculo, e é a mesma usada para reconstruir o risco de
cada ciclo no histórico do bairro. Se um bairro não foi monitorado na análise mais nova, ele continua com a sua
última avaliação possível e o cartão avisa que o dado é de um ciclo anterior (em vez de tratá-lo como "0 ovos").

## 3. Machine learning: o que está no sistema e o que foi estudado à parte

**É importante separar duas coisas.**

### 3.1 No aplicativo hoje: regra estatística, não ML treinado

O risco mostrado no painel é uma **regra estatística explicável** (a razão acima). Foi uma decisão consciente:
com ~24 ciclos por bairro por ano, um modelo treinado teria pouca base, e a regra é auditável — o gestor consegue
entender *por que* um bairro está em risco alto. Ela também é o ponto de comparação ("baseline") do ML.

### 3.2 No projeto de ML (`ovitrampas-ml`): o que foi feito

O trabalho de aprendizado de máquina (disciplina de ML, AV1/AV2) usou **dados de casos de arboviroses**
(dengue, chikungunya e zika, 2019–2024: 68.154 notificações → 12.384 linhas de bairro × ciclo, 86 bairros):

- **Problema:** classificar, para cada bairro e ciclo de 15 dias, o risco (baixo/médio/alto) **usando só o passado**.
- **Cuidados contra vazamento de dados:** divisão **por tempo** (treino 2019–2023, teste 2024), média histórica
  calculada só com o treino, variáveis somente de ciclos anteriores.
- **Variáveis (10):** casos dos 2 ciclos anteriores, média móvel de 3, tendência, histórico relativo à média do
  bairro, perfil do bairro, total da cidade no ciclo anterior, ciclo e mês.
- **Modelos comparados:** dois baselines ("sempre risco baixo" e "repete o ciclo anterior"), Regressão Logística,
  Random Forest, Gradient Boosting, Perceptron e MLP (rede neural). Hiperparâmetros escolhidos com **validação
  temporal** (2022 e 2023), sem olhar o teste.
- **Métricas:** F1 macro (as três classes com o mesmo peso), recall e precisão do risco alto, AUC. A acurácia sozinha
  engana: "sempre risco baixo" acerta 82% e não alerta ninguém.
- **Resultado:** o modelo final foi um **Random Forest** (300 árvores) com alerta por cota (os X% bairros mais
  prováveis). Teve a melhor consistência entre 2022–2024 (F1 macro médio 0,451 contra 0,445 da regra de
  persistência) e ordena melhor os bairros (**AUC 0,80 contra 0,72**). A MLP teve o maior recall do risco alto
  (0,547), mas nota geral menor.
- **Limites, ditos com franqueza:** o ganho sobre a regra simples é modesto; o risco "médio" é difícil de prever;
  cerca de **48% dos casos de risco alto são surtos súbitos** sem sinal no histórico recente, que nenhum modelo
  previu.

**Conexão com a plataforma:** o modelo treinado (`modelo_risco_final.joblib`) **ainda não está integrado** ao app.
A integração está prevista como próximo passo: usar o Random Forest como segunda opinião ao lado da regra e cruzar
ovos de ovitrampa com casos notificados (o histórico por bairro já foi desenhado para receber essa camada).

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
   ├─ previsao/   cálculo de risco e alertas (+ agendador semanal APScheduler)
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
- **Para crescer:** trocar SQLite por PostgreSQL (`OVITRAMPAS_DB_URL`), mover limites de taxa para Redis, integrar o
  modelo de ML e as notificações de casos como segunda fonte.
