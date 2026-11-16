const API = ""; // mesma origem (servido pelo próprio FastAPI)

let bairrosPorId = {};
let distritosPorId = {};
let armadilhas = [];
let riscos = [];
let ciclosGlobal = [];
let distritosLista = [];
let totalBairrosCache = null; // bairros do Recife inteiro (do bairros.geojson) -- pro % de cobertura
let indicadoresCarregados = false;

const NIVEL_LABEL = { baixo: "Baixo", medio: "Médio", alto: "Alto", indisponivel: "Indisponível" };
const STATUS_ALERTA = [
  ["novo", "Novo"],
  ["visto", "Visto"],
  ["em_acao", "Em ação"],
  ["resolvido", "Resolvido"],
];

const $ = (id) => document.getElementById(id);

function esc(texto) {
  return String(texto).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

/* ---------- sessão e requisições ---------- */
let csrfToken = null;
let sessao = null; // resposta de /auth/me: usuário, perfil e permissões
const METODOS_SEGUROS = ["GET", "HEAD", "OPTIONS"];
const ROTULO_PAPEL = { admin: "administrador", analista: "analista", supervisor: "supervisor", agente: "agente de campo", gestor: "gestor" };
const JSON_CABECALHO = { "Content-Type": "application/json" };

class ErroApi extends Error {
  constructor(mensagem, status) {
    super(mensagem);
    this.status = status;
  }
}

// O servidor é quem decide o que cada perfil pode; isto só esconde o que não adianta mostrar.
const temPermissao = (p) => !!sessao && sessao.permissoes.includes(p);
const irParaLogin = () => location.replace("/login.html");

async function buscarJson(caminho, opcoes = {}, tentouReautenticar = false) {
  const metodo = (opcoes.method || "GET").toUpperCase();
  const cabecalhos = new Headers(opcoes.headers || {});
  // Toda escrita leva o token CSRF da sessão (o cookie sozinho não basta: o servidor confere o cabeçalho).
  if (!METODOS_SEGUROS.includes(metodo) && csrfToken) cabecalhos.set("X-CSRF-Token", csrfToken);
  const resp = await fetch(API + caminho, { ...opcoes, headers: cabecalhos, credentials: "same-origin" });

  if (resp.status === 401) {
    irParaLogin();
    throw new ErroApi("Sessão expirada. Entre de novo.", 401);
  }
  if (!resp.ok) {
    let detalhe = "";
    try {
      const corpo = await resp.json();
      if (typeof corpo.detail === "string") detalhe = corpo.detail;
      else if (resp.status === 422) detalhe = "Dados inválidos. Confira os campos.";
    } catch { /* corpo sem JSON */ }
    if (resp.status === 403 && detalhe.startsWith("Troca de senha")) irParaLogin();
    // Ação crítica: o servidor pede o 2º fator de novo (step-up). Pede o código e repete a chamada uma vez.
    if (resp.status === 403 && detalhe.startsWith("Reautenticação") && !tentouReautenticar) {
      const codigo = window.prompt("Ação sensível. Digite o código de 6 dígitos do seu aplicativo autenticador (aguarde o código novo se acabou de entrar):");
      if (codigo) {
        await buscarJson("/auth/mfa/reautenticar", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ codigo: codigo.trim() }) }, true);
        return buscarJson(caminho, opcoes, true);
      }
    }
    throw new ErroApi(detalhe || `Erro ${resp.status}`, resp.status);
  }
  return resp.json();
}

async function carregarSessao() {
  const resp = await fetch("/auth/me", { credentials: "same-origin" });
  if (!resp.ok) { irParaLogin(); return false; }
  const me = await resp.json();
  if (me.troca_senha_obrigatoria) { irParaLogin(); return false; }
  sessao = me;
  csrfToken = me.csrf_token;
  aplicarPermissoes();
  document.body.classList.remove("carregando");
  return true;
}

// Só administrador, e só se existir uma base sintética gerada. A faixa fica laranja (e avisa) enquanto ela estiver ativa.
function aplicarBase() {
  const trocavel = sessao.bases_disponiveis.length > 1;
  const sintetica = sessao.base_ativa === "sintetica";
  $("barra-base").hidden = !trocavel;
  $("barra-base").classList.toggle("sintetica", sintetica);
  $("base-ativa").value = sessao.base_ativa;
  $("barra-base-texto").textContent = sintetica
    ? "BASE SINTÉTICA: parte dos dados foi gerada para teste. Não use para decisões."
    : "Base real.";
}

$("base-ativa").addEventListener("change", async (ev) => {
  const nova = ev.target.value;
  try {
    await buscarJson("/auth/base", { method: "POST", headers: JSON_CABECALHO, body: JSON.stringify({ base: nova }) });
    location.reload(); // tudo na tela (risco, mapa, gráficos) passa a vir da outra base
  } catch (err) {
    ev.target.value = sessao.base_ativa;
    mostrarStatus(err.message, true);
  }
});

function aplicarPermissoes() {
  aplicarBase();
  $("usuario-chip").textContent = `${sessao.nome} · ${ROTULO_PAPEL[sessao.papel] ?? sessao.papel}`;
  $("btn-recalcular").hidden = !temPermissao("risco:recalcular");
  const podeRegistrar = temPermissao("coleta:registrar");
  const podeCiclo = temPermissao("ciclo:criar");
  const podeImportar = temPermissao("coleta:importar");
  $("card-registrar").hidden = !podeRegistrar;
  $("card-ciclo").hidden = !podeCiclo;
  $("card-importar").hidden = !podeImportar;
  $("nav-coleta").hidden = !(podeRegistrar || podeCiclo || podeImportar);
  $("nav-admin").hidden = !temPermissao("usuarios:gerir");
}

$("btn-sair").addEventListener("click", async () => {
  try { await buscarJson("/auth/logout", { method: "POST" }); } catch { /* já sem sessão */ }
  irParaLogin();
});

function formatarNumero(valor, casas = 1) {
  if (valor === null || valor === undefined) return "—";
  return Number(valor).toFixed(casas).replace(".", ",");
}

let timerAviso;
function mostrarStatus(msg, erro = false) {
  const el = $("aviso");
  el.textContent = msg;
  el.classList.toggle("erro", erro);
  el.classList.add("on");
  clearTimeout(timerAviso);
  timerAviso = setTimeout(() => el.classList.remove("on"), erro ? 5000 : 3200);
}

/* ---------- abas ---------- */
document.querySelectorAll("nav button").forEach((b) =>
  b.addEventListener("click", () => {
    document.querySelectorAll("nav button").forEach((x) => x.classList.toggle("ativa", x === b));
    document.querySelectorAll(".aba").forEach((a) => a.classList.toggle("ativa", a.id === `aba-${b.dataset.aba}`));
    document.querySelector("main").scrollTop = 0;
  }),
);

/* ---------- referências ---------- */
function nomeBairro(id) { return bairrosPorId[id]?.nome ?? `#${id}`; }
function nomeDistritoDoBairro(id) { return distritosPorId[bairrosPorId[id]?.distrito_id] ?? "—"; }

// Análises chegam parciais: um bairro sem coleta no ciclo mais recente continua valendo pelo último
// dado dele. Em vez de esconder isso, o cartão avisa de qual ciclo é a avaliação.
function avisoDefasado(r) {
  if (!r || !ciclosGlobal.length) return "";
  const ultimo = ciclosGlobal.reduce((a, c) => (c.numero > a.numero ? c : a));
  if (r.ciclo_id === ultimo.id) return "";
  const proprio = ciclosGlobal.find((c) => c.id === r.ciclo_id);
  return `<div class="aviso-defasado">Sem coleta no ciclo ${ultimo.numero}: vale o último dado, do ciclo ${proprio ? proprio.numero : "?"}.</div>`;
}

function preencher(select, itens, valorDe, rotuloDe) {
  select.innerHTML = "";
  for (const item of itens) {
    const opt = document.createElement("option");
    opt.value = valorDe(item);
    opt.textContent = rotuloDe(item);
    select.appendChild(opt);
  }
}

function armadilhasDoBairro() {
  const bairroId = Number($("coleta-bairro").value);
  preencher($("coleta-armadilha"), armadilhas.filter((a) => a.bairro_id === bairroId), (a) => a.codigo, (a) => a.codigo);
}

async function carregarReferencias() {
  const [distritos, bairros, arms, ciclos] = await Promise.all([
    buscarJson("/coleta/distritos"),
    buscarJson("/coleta/bairros"),
    buscarJson("/coleta/armadilhas"),
    buscarJson("/coleta/ciclos"),
  ]);
  distritosPorId = Object.fromEntries(distritos.map((d) => [d.id, d.nome]));
  bairrosPorId = Object.fromEntries(bairros.map((b) => [b.id, b]));
  armadilhas = arms;
  distritosLista = distritos;
  ciclosGlobal = ciclos;

  const opcaoTodos = '<option value="">Todos os distritos</option>';
  $("filtro-distrito").innerHTML = opcaoTodos;
  for (const d of distritos) $("filtro-distrito").insertAdjacentHTML("beforeend", `<option value="${d.id}">${esc(d.nome)}</option>`);

  const ordenados = [...bairros].sort((a, b) => a.nome.localeCompare(b.nome));
  preencher($("coleta-bairro"), ordenados, (b) => b.id, (b) => b.nome);
  armadilhasDoBairro();

  // "Contagem" do ciclo mais recente vem primeiro (e fica selecionada por padrão): é o modo que
  // mostra dado de todos os bairros já monitorados, mesmo sem histórico pra calcular risco --
  // "Risco atual" só colore os poucos bairros que já têm os ciclos anteriores exigidos.
  $("mapa-modo").innerHTML = "";
  const ciclosDesc = [...ciclos].reverse();
  ciclosDesc.forEach((c, i) => {
    const data = c.data_inicio ? ` · ${new Date(c.data_inicio + "T00:00").toLocaleDateString("pt-BR")}` : "";
    const rotulo = i === 0 ? `Contagem · Ciclo ${c.numero}${data} (mais recente)` : `Contagem · Ciclo ${c.numero}${data}`;
    $("mapa-modo").insertAdjacentHTML("beforeend", `<option value="${c.numero}">${rotulo}</option>`);
  });
  $("mapa-modo").insertAdjacentHTML("beforeend", '<option value="risco">Risco calculado (só bairros com histórico)</option>');

  preencher($("coleta-ciclo"), [...ciclos].reverse(), (c) => c.numero, (c) => {
    const data = c.data_inicio ? ` · ${new Date(c.data_inicio + "T00:00").toLocaleDateString("pt-BR")}` : "";
    return `Ciclo ${c.numero}${data}`;
  });
}

/* ---------- resumo do topo ---------- */
function atualizarKpis(alertas) {
  $("kpi-bairros").textContent = riscos.length;
  $("kpi-risco-alto").textContent = riscos.filter((r) => r.nivel_risco === "alto").length;
  $("kpi-alertas").textContent = alertas.length;
  $("kpi-atualizado").textContent = new Date().toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
  const p = $("pontinho");
  p.textContent = alertas.length;
  p.style.display = alertas.length ? "grid" : "none";
}

/* ---------- alertas ---------- */
async function carregarAlertas() {
  const podeGerir = temPermissao("alerta:gerir");
  const distrito = $("filtro-distrito").value;
  const query = distrito ? `?distrito_id=${distrito}` : "";
  const alertas = await buscarJson(`/dashboard/central-de-alertas${query}`);
  const container = $("alertas-container");

  if (alertas.length === 0) {
    container.innerHTML = '<p class="vazio">Nenhum alerta no momento. 🌿</p>';
    return alertas;
  }

  container.innerHTML = alertas.map((a) => `
    <article class="item alto" data-id="${a.id}">
      <div class="item-topo">
        <div>
          <div class="item-nome">${esc(nomeBairro(a.bairro_id))}</div>
          <div class="item-sub">${esc(nomeDistritoDoBairro(a.bairro_id))} · ${new Date(a.criado_em).toLocaleDateString("pt-BR")}</div>
        </div>
        <span class="selo alto">Alto previsto</span>
      </div>
      <div class="numeros">
        <div>Ciclo atual<b>${a.contagem_atual}</b></div>
        <div>Média histórica<b>${formatarNumero(a.media_historica)}</b></div>
        <div>Razão<b>${a.razao ? formatarNumero(a.razao, 2) + "×" : "—"}</b></div>
      </div>
      <div class="status-linha">
        ${STATUS_ALERTA.map(([v, r]) => `<button data-status="${v}" class="${v === a.status ? "on" : ""}"${podeGerir ? "" : ' disabled title="Seu perfil só consulta alertas"'}>${r}</button>`).join("")}
      </div>
    </article>
  `).join("");

  container.querySelectorAll(".item").forEach((card) => {
    card.querySelectorAll("[data-status]").forEach((btn) =>
      btn.addEventListener("click", async () => {
        const id = card.dataset.id;
        const novo = btn.dataset.status;
        try {
          await buscarJson(`/previsao/alertas/${id}/status?novo_status=${novo}`, { method: "POST" });
          mostrarStatus(`Alerta marcado como "${STATUS_ALERTA.find(([v]) => v === novo)[1]}".`);
          if (novo === "resolvido") {
            await atualizarTudo();
          } else {
            card.querySelectorAll("[data-status]").forEach((b) => b.classList.toggle("on", b === btn));
          }
        } catch (err) {
          mostrarStatus(`Não foi possível atualizar o alerta. ${err.message}`, true);
        }
      }),
    );
  });

  return alertas;
}

/* ---------- risco por bairro ---------- */
let nivelAtivo = "";

function desenharRisco() {
  const container = $("risco-container");
  if (riscos.length === 0) {
    container.innerHTML = '<p class="vazio">Nenhum cálculo ainda. Toque em ↻ no topo para calcular.</p>';
    return;
  }
  const termo = $("busca-bairro").value.trim().toLowerCase();
  const lista = riscos
    .filter((r) => !nivelAtivo || r.nivel_risco === nivelAtivo)
    .filter((r) => !termo || nomeBairro(r.bairro_id).toLowerCase().includes(termo))
    .sort((a, b) => nomeBairro(a.bairro_id).localeCompare(nomeBairro(b.bairro_id)));

  if (lista.length === 0) {
    container.innerHTML = '<p class="vazio">Nenhum bairro encontrado.</p>';
    return;
  }

  container.innerHTML = lista.map((r) => `
    <article class="item ${esc(r.nivel_risco)}">
      <div class="item-topo">
        <div>
          <div class="item-nome">${esc(nomeBairro(r.bairro_id))}</div>
          <div class="item-sub">${esc(nomeDistritoDoBairro(r.bairro_id))}</div>
        </div>
        <span class="selo ${esc(r.nivel_risco)}">${esc(NIVEL_LABEL[r.nivel_risco] ?? r.nivel_risco)}</span>
      </div>
      <div class="numeros">
        <div>Ciclo atual<b>${r.contagem_atual}</b></div>
        <div>Média<b>${formatarNumero(r.media_historica)}</b></div>
        <div>Chance de alto<b>${r.prob_alto == null ? "—" : Math.round(r.prob_alto * 100) + "%"}</b></div>
        <div>Ciclos<b>${r.ciclos_considerados}</b></div>
      </div>
      ${avisoDefasado(r)}
      <button class="btn-link" data-historico="${r.bairro_id}">Ver histórico</button>
    </article>
  `).join("");
}

// um listener só no container (os cartões são redesenhados a cada filtro)
$("risco-container").addEventListener("click", (ev) => {
  const botao = ev.target.closest("[data-historico]");
  if (botao) abrirHistorico(Number(botao.dataset.historico));
});

async function carregarRisco() {
  riscos = await buscarJson("/dashboard/risco-por-bairro");
  desenharRisco();
}

$("busca-bairro").addEventListener("input", desenharRisco);
$("chips-risco").addEventListener("click", (ev) => {
  const chip = ev.target.closest(".chip");
  if (!chip) return;
  nivelAtivo = chip.dataset.nivel;
  document.querySelectorAll("#chips-risco .chip").forEach((c) => c.classList.toggle("on", c === chip));
  desenharRisco();
});

/* ---------- mapa ---------- */
const semAcento = (s) => s.normalize("NFD").replace(/[̀-ͯ]/g, "").toUpperCase().trim();
const NS = "http://www.w3.org/2000/svg";

let geo = null;            // features com o caminho SVG já calculado
let bairroPorNome = {};    // nome sem acento -> bairro
let contagensCiclo = {};   // bairro_id -> contagem (quando um ciclo está selecionado)
let bairroSelecionado = null;

function montarGeometria(json) {
  const pontos = [];
  const percorre = (c, fn) => (typeof c[0] === "number" ? fn(c) : c.forEach((x) => percorre(x, fn)));
  json.features.forEach((f) => percorre(f.geometry.coordinates, (p) => pontos.push(p)));
  const lons = pontos.map((p) => p[0]);
  const lats = pontos.map((p) => p[1]);
  const minLon = Math.min(...lons), maxLat = Math.max(...lats);
  const latMedia = (maxLat + Math.min(...lats)) / 2;
  const kx = Math.cos((latMedia * Math.PI) / 180);
  const largura = (Math.max(...lons) - minLon) * kx;
  const altura = maxLat - Math.min(...lats);
  const escala = 1000 / Math.max(largura, altura);
  const proj = (p) => [((p[0] - minLon) * kx * escala).toFixed(1), ((maxLat - p[1]) * escala).toFixed(1)];

  const svg = $("mapa-svg");
  svg.setAttribute("viewBox", `0 0 ${(largura * escala).toFixed(0)} ${(altura * escala).toFixed(0)}`);

  return json.features.map((f) => {
    const poligonos = f.geometry.type === "Polygon" ? [f.geometry.coordinates] : f.geometry.coordinates;
    const d = poligonos
      .map((poli) => poli.map((anel) => "M" + anel.map((p) => proj(p).join(",")).join("L") + "Z").join(""))
      .join("");
    return { nome: f.properties.nome, d };
  });
}

function nivelDoBairro(id) {
  return riscos.find((r) => r.bairro_id === id)?.nivel_risco ?? "indisponivel";
}

function classesCiclo() {
  const valores = Object.values(contagensCiclo).filter((v) => v > 0).sort((a, b) => a - b);
  if (valores.length === 0) return [];
  const q = (p) => valores[Math.min(valores.length - 1, Math.floor(p * valores.length))];
  return [...new Set([q(0.25), q(0.5), q(0.75)])]; // limites superiores das classes 1..3; acima = classe 4
}

function classeDoValor(v, limites) {
  if (v <= 0) return "c0";
  const i = limites.findIndex((l) => v <= l);
  return `c${(i === -1 ? limites.length : i) + 1}`;
}

async function desenharMapa() {
  const modo = $("mapa-modo").value;
  const svg = $("mapa-svg");
  if (!geo) {
    const json = await buscarJson("/bairros.geojson");
    geo = montarGeometria(json);
    bairroPorNome = Object.fromEntries(Object.values(bairrosPorId).map((b) => [semAcento(b.nome), b]));
    svg.innerHTML = "";

    // padrão hachurado usado por path.indisponivel (ver CSS) -- criado uma vez
    // aqui porque svg.innerHTML="" acima apagaria uma <defs> escrita no HTML.
    const defs = document.createElementNS(NS, "defs");
    defs.innerHTML = `
      <pattern id="hachura-indisponivel" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
        <rect width="6" height="6" fill="#ded7c4" />
        <rect width="2.5" height="6" fill="#a89f88" />
      </pattern>`;
    svg.appendChild(defs);

    for (const g of geo) {
      const p = document.createElementNS(NS, "path");
      p.setAttribute("d", g.d);
      p.dataset.nome = g.nome;
      svg.appendChild(p);
    }
    svg.addEventListener("click", (ev) => {
      const p = ev.target.closest("path");
      if (p) selecionarBairro(p.dataset.nome);
    });
  }

  contagensCiclo = {};
  let limites = [];
  if (modo !== "risco") {
    const lista = await buscarJson(`/dashboard/contagem-por-bairro?ciclo_numero=${modo}`);
    contagensCiclo = Object.fromEntries(lista.map((x) => [x.bairro_id, x.contagem]));
    limites = classesCiclo();
  }

  svg.querySelectorAll("path").forEach((p) => {
    const b = bairroPorNome[p.dataset.nome];
    const sel = p.classList.contains("sel");
    p.setAttribute("class", sel ? "sel" : "");
    if (!b) return;
    p.classList.add(modo === "risco" ? nivelDoBairro(b.id) : classeDoValor(contagensCiclo[b.id] ?? 0, limites));
  });

  $("mapa-legenda").innerHTML =
    modo === "risco"
      ? [
          [`<i style="background:var(--alto)"></i>`, "Alto"],
          [`<i style="background:var(--medio)"></i>`, "Médio"],
          [`<i style="background:var(--baixo)"></i>`, "Baixo"],
          [`<i class="hachura"></i>`, "Indisponível (monitorado, sem histórico ainda)"],
          [`<i class="branco"></i>`, "Fora da base de dado atual"],
        ].map(([sw, r]) => `<span>${sw}${r}</span>`).join("")
      : ["#ece7d8", "#e8cf9a", "#dba25a", "#c56a3a", "#8f2f22"]
          .map((c, i) => `<span><i style="background:${c}"></i>${["Zero", "Baixo", "Médio", "Alto", "Muito alto"][i]}</span>`).join("") +
        `<span><i class="branco"></i>Fora da base de dado atual</span>`;

  if (bairroSelecionado) selecionarBairro(bairroSelecionado);
}

function selecionarBairro(nome) {
  bairroSelecionado = nome;
  $("mapa-svg").querySelectorAll("path").forEach((p) => p.classList.toggle("sel", p.dataset.nome === nome));
  const alvo = $("mapa-svg").querySelector(`path[data-nome="${CSS.escape(nome)}"]`);
  if (alvo) alvo.parentNode.appendChild(alvo); // traz o contorno pra frente
  const b = bairroPorNome[nome];
  const det = $("mapa-detalhe");
  if (!b) {
    det.innerHTML = `<article class="item indisponivel"><div class="item-nome">${esc(nome)}</div><div class="item-sub">Sem registros de coleta para este bairro.</div></article>`;
    return;
  }
  const r = riscos.find((x) => x.bairro_id === b.id);
  const nivel = r?.nivel_risco ?? "indisponivel";
  const modo = $("mapa-modo").value;
  const extra = modo !== "risco" ? `<div>Ciclo ${esc(modo)}<b>${contagensCiclo[b.id] ?? 0}</b></div>` : "";
  det.innerHTML = `
    <article class="item ${esc(nivel)}">
      <div class="item-topo">
        <div><div class="item-nome">${esc(b.nome)}</div><div class="item-sub">${esc(nomeDistritoDoBairro(b.id))}</div></div>
        <span class="selo ${esc(nivel)}">${esc(NIVEL_LABEL[nivel])}</span>
      </div>
      <div class="numeros">
        ${extra}
        <div>Ciclo atual<b>${r ? r.contagem_atual : "—"}</b></div>
        <div>Média<b>${r ? formatarNumero(r.media_historica) : "—"}</b></div>
        <div>Chance de alto<b>${r && r.prob_alto != null ? Math.round(r.prob_alto * 100) + "%" : "—"}</b></div>
      </div>
      ${avisoDefasado(r)}
      <button class="btn-link" data-historico="${b.id}">Ver histórico deste bairro</button>
    </article>`;
}

$("mapa-detalhe").addEventListener("click", (ev) => {
  const botao = ev.target.closest("[data-historico]");
  if (botao) abrirHistorico(Number(botao.dataset.historico));
});

$("mapa-modo").addEventListener("change", () => desenharMapa().catch((e) => mostrarStatus(`Erro no mapa. ${e.message}`, true)));
document.querySelector('nav [data-aba="mapa"]').addEventListener("click", () =>
  desenharMapa().catch((e) => mostrarStatus(`Erro ao carregar o mapa. ${e.message}`, true)),
);

/* ---------- indicadores ---------- */
function fmtData(iso) {
  return new Date(iso + "T00:00").toLocaleDateString("pt-BR");
}

async function totalBairrosRecife() {
  if (totalBairrosCache !== null) return totalBairrosCache;
  const json = await buscarJson("/bairros.geojson");
  totalBairrosCache = json.features.length;
  return totalBairrosCache;
}

// interpola entre um tom claro e o verde-escuro da marca (--mata) -- ramp de UM
// hue só (magnitude), deliberadamente distinto dos tons de risco (vermelho/laranja/
// verde) usados no mapa e na aba Bairros, pra não passar a impressão errada de que
// estas barras também representam nível de risco.
function corSequencial(t) {
  const claro = [223, 234, 227]; // #dfeae3
  const escuro = [31, 61, 54]; // --mata #1f3d36
  const rgb = claro.map((c, i) => Math.round(c + (escuro[i] - c) * t));
  return `rgb(${rgb.join(",")})`;
}

function desenharBarrasH(containerId, linhas) {
  const el = $(containerId);
  if (!linhas.length) {
    el.innerHTML = '<p class="sem-dado-mini">Sem dado ainda.</p>';
    return;
  }
  const max = Math.max(...linhas.map((l) => l.total), 1);
  el.innerHTML = linhas
    .map((l) => {
      const t = l.total / max;
      return `
        <div class="barra-h-linha">
          <span class="barra-h-rotulo" title="${esc(l.nome)}">${esc(l.nome)}</span>
          <span class="barra-h-trilho"><span class="barra-h-preenchido" style="width:${(t * 100).toFixed(1)}%; background:${corSequencial(0.22 + t * 0.78)}"></span></span>
          <span class="barra-h-valor">${l.total.toLocaleString("pt-BR")}</span>
        </div>`;
    })
    .join("");
}

async function desenharKpisIndicadores() {
  const total = await totalBairrosRecife().catch(() => null);
  const cobertura = total ? Math.round((riscos.length / total) * 100) : null;
  const distritosComRisco = new Set(
    riscos.filter((r) => r.nivel_risco !== "indisponivel").map((r) => bairrosPorId[r.bairro_id]?.distrito_id),
  ).size;
  const totalDistritos = distritosLista.length || 8;
  const alto = riscos.filter((r) => r.nivel_risco === "alto").length;

  const tiles = [
    [riscos.length, "bairros monitorados", false],
    [cobertura !== null ? `${cobertura}%` : "—", "cobertura do Recife", false],
    [`${distritosComRisco}/${totalDistritos}`, "distritos com risco calculável", false],
    [alto, "bairros em risco alto agora", alto > 0],
  ];
  $("indicadores-kpis").innerHTML = tiles
    .map(([v, l, acento]) => `<div class="kpi-tile${acento ? " acento" : ""}"><b>${v}</b><span>${esc(l)}</span></div>`)
    .join("");
}

function popularSelectDistritoIndicadores() {
  if ($("indicadores-distrito").options.length) return;
  preencher($("indicadores-distrito"), distritosLista, (d) => d.id, (d) => d.nome);
}

async function desenharTendencia() {
  popularSelectDistritoIndicadores();
  if (!$("indicadores-distrito").options.length) return;
  const distritoId = $("indicadores-distrito").value;
  const nomeDistrito = distritosPorId[distritoId] ?? `Distrito ${distritoId}`;
  const pontos = await buscarJson(`/dashboard/serie-historica?distrito_id=${distritoId}`);
  const svg = $("grafico-tendencia");

  if (pontos.length < 2) {
    svg.innerHTML = "";
    $("indicadores-tendencia-legenda").textContent = pontos.length
      ? `${nomeDistrito} só tem 1 ciclo de dado até agora -- sem histórico suficiente pra tendência.`
      : `${nomeDistrito} ainda não tem coleta registrada.`;
    return;
  }

  $("indicadores-tendencia-legenda").textContent =
    `${nomeDistrito} -- ${pontos.length} ciclos, de ${fmtData(pontos[0].data_inicio)} a ${fmtData(pontos[pontos.length - 1].data_inicio)}.`;

  const W = 600, H = 160, PAD_X = 8, PAD_Y = 14;
  const valores = pontos.map((p) => p.total);
  const min = Math.min(...valores), max = Math.max(...valores);
  const escalaX = (i) => PAD_X + (i * (W - 2 * PAD_X)) / (pontos.length - 1);
  const escalaY = (v) => H - PAD_Y - ((v - min) / (max - min || 1)) * (H - 2 * PAD_Y);
  const coords = pontos.map((p, i) => [escalaX(i), escalaY(p.total)]);

  const linha = coords.map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`).join("");
  const area = `${linha} L${coords[coords.length - 1][0].toFixed(1)},${H - PAD_Y} L${coords[0][0].toFixed(1)},${H - PAD_Y} Z`;

  svg.innerHTML = `
    <path class="tendencia-area" d="${area}"></path>
    <path class="tendencia-linha" d="${linha}"></path>
    <line class="tendencia-guia" id="tendencia-guia" x1="0" y1="0" x2="0" y2="${H}"></line>
    ${coords.map(([x, y], i) => `<circle class="tendencia-ponto" data-i="${i}" cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="4"></circle>`).join("")}
  `;

  const tooltip = $("tendencia-tooltip");
  const guia = $("tendencia-guia");

  function mostrarPonto(i) {
    const p = pontos[i];
    const [x, y] = coords[i];
    guia.setAttribute("x1", x);
    guia.setAttribute("x2", x);
    guia.style.opacity = 1;
    svg.querySelectorAll(".tendencia-ponto").forEach((c) => c.classList.toggle("hover", Number(c.dataset.i) === i));
    tooltip.style.opacity = 1;
    tooltip.style.left = `${(x / W) * 100}%`;
    tooltip.style.top = `${(y / H) * 100}%`;
    tooltip.textContent = `Ciclo ${p.ciclo_numero} · ${fmtData(p.data_inicio)}: ${p.total.toLocaleString("pt-BR")} ovos`;
  }
  function esconderPonto() {
    guia.style.opacity = 0;
    svg.querySelectorAll(".tendencia-ponto").forEach((c) => c.classList.remove("hover"));
    tooltip.style.opacity = 0;
  }

  svg.onpointermove = (ev) => {
    const rect = svg.getBoundingClientRect();
    const xRel = ((ev.clientX - rect.left) / rect.width) * W;
    let melhor = 0, menorDist = Infinity;
    coords.forEach(([x], i) => {
      const d = Math.abs(x - xRel);
      if (d < menorDist) { menorDist = d; melhor = i; }
    });
    mostrarPonto(melhor);
  };
  svg.onpointerleave = esconderPonto;
}

function desenharDistribuicaoRisco() {
  const contagens = { alto: 0, medio: 0, baixo: 0, indisponivel: 0 };
  riscos.forEach((r) => { contagens[r.nivel_risco] = (contagens[r.nivel_risco] ?? 0) + 1; });
  const total = riscos.length || 1;
  const ordem = ["alto", "medio", "baixo", "indisponivel"];

  $("indicadores-risco-empilhado").innerHTML = ordem
    .map((k) => `<div class="seg-${k}" style="width:${((contagens[k] / total) * 100).toFixed(2)}%" title="${NIVEL_LABEL[k]}: ${contagens[k]}"></div>`)
    .join("");

  $("indicadores-risco-legenda").innerHTML = ordem
    .map((k) => {
      const swatch = k === "indisponivel" ? '<i class="hachura"></i>' : `<i style="background:var(--${k})"></i>`;
      return `<span>${swatch}${NIVEL_LABEL[k]}: ${contagens[k]}</span>`;
    })
    .join("");
}

async function desenharComparacaoEDistritosERanking() {
  const ultimo = ciclosGlobal.length ? Math.max(...ciclosGlobal.map((c) => c.numero)) : null;
  if (ultimo === null) {
    desenharBarrasH("indicadores-distritos", []);
    desenharBarrasH("indicadores-ranking", []);
    return;
  }
  const lista = await buscarJson(`/dashboard/contagem-por-bairro?ciclo_numero=${ultimo}`);

  const porDistrito = {};
  lista.forEach(({ bairro_id, contagem }) => {
    const distritoId = bairrosPorId[bairro_id]?.distrito_id;
    if (distritoId == null) return;
    porDistrito[distritoId] = (porDistrito[distritoId] ?? 0) + contagem;
  });
  const comparacao = Object.entries(porDistrito)
    .map(([id, total]) => ({ nome: distritosPorId[id] ?? `Distrito ${id}`, total }))
    .sort((a, b) => b.total - a.total);
  desenharBarrasH("indicadores-distritos", comparacao);

  const ranking = lista
    .map(({ bairro_id, contagem }) => ({ nome: bairrosPorId[bairro_id]?.nome ?? `#${bairro_id}`, total: contagem }))
    .sort((a, b) => b.total - a.total)
    .slice(0, 10);
  desenharBarrasH("indicadores-ranking", ranking);
}

async function desenharAlertasPorStatus() {
  const todos = await buscarJson("/dashboard/central-de-alertas?incluir_resolvidos=true");
  if (!todos.length) {
    desenharBarrasH("indicadores-alertas-status", []);
    return;
  }
  const contagens = {};
  todos.forEach((a) => { contagens[a.status] = (contagens[a.status] ?? 0) + 1; });
  desenharBarrasH(
    "indicadores-alertas-status",
    STATUS_ALERTA.map(([v, r]) => ({ nome: r, total: contagens[v] ?? 0 })),
  );
}

/* ---------- histórico por bairro ---------- */
const NS_SVG = "http://www.w3.org/2000/svg";
const redesenhosHistorico = {}; // id do contêiner -> função que redesenha (usado no resize)

function fmtDataHora(iso) {
  // o servidor manda UTC sem fuso ("2026-11-10T17:25:00"): sem o "Z" o navegador leria como hora local
  const d = new Date(/[zZ]$|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
  return d.toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" });
}

function popularSelectHistorico() {
  const sel = $("hist-bairro");
  if (sel.options.length) return;
  const ordenados = Object.values(bairrosPorId).sort((a, b) => a.nome.localeCompare(b.nome));
  preencher(sel, ordenados, (b) => b.id, (b) => b.nome);
  // começa pelo bairro mais urgente (maior razão); sem risco calculado, pelo de mais ovos
  const urgente = [...riscos].sort((a, b) => (b.razao ?? -1) - (a.razao ?? -1) || b.contagem_atual - a.contagem_atual)[0];
  if (urgente) sel.value = String(urgente.bairro_id);
}

function abrirHistorico(bairroId) {
  popularSelectHistorico();
  $("hist-bairro").value = String(bairroId); // antes de trocar de aba: o carregamento da aba lê este valor
  document.querySelector('nav [data-aba="indicadores"]').click();
  $("painel-historico").scrollIntoView({ behavior: "smooth", block: "start" });
}

// Escala "bonita" pro eixo Y: passo de 1, 2, 2,5, 5 ou 10 × potência de 10.
function escalaBonita(max, alvoTicks = 4) {
  if (!(max > 0)) return { max: 1, passo: 0.25 };
  const bruto = max / alvoTicks;
  const potencia = Math.pow(10, Math.floor(Math.log10(bruto)));
  const n = bruto / potencia;
  const passo = (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * potencia;
  return { max: Math.ceil(max / passo - 1e-9) * passo, passo };
}

function fmtEixo(v) {
  return v >= 10000
    ? `${(v / 1000).toLocaleString("pt-BR", { maximumFractionDigits: 0 })} mil`
    : v.toLocaleString("pt-BR", { maximumFractionDigits: 2 });
}

/* Gráfico SVG genérico (linhas e/ou barras) com eixos, grade, linhas de referência e tooltip.
   cfg = { pontos:[{eixo, dica}], series:[{tipo:"linha"|"barras", classe, valores:[n|null], classes?:[...], area?, marcadores?}],
           limiares?:[{valor, classe, rotulo}] }
   O SVG é montado com a largura REAL do contêiner (1 unidade = 1 px), então o texto não encolhe no celular. */
function desenharGrafico(idContainer, cfg) {
  redesenhosHistorico[idContainer] = () => desenharGrafico(idContainer, cfg);
  const el = $(idContainer);
  const n = cfg.pontos.length;
  if (!n) { el.innerHTML = ""; return; }

  const W = Math.max(el.clientWidth || 300, 260), H = 190;
  const m = { e: 44, d: 12, t: 12, b: 24 };
  const x0 = m.e, x1 = W - m.d, y0 = H - m.b, y1 = m.t;
  const todos = cfg.series.flatMap((s) => s.valores).filter((v) => v != null);
  const { max: yMax, passo } = escalaBonita(Math.max(0, ...todos, ...(cfg.limiares ?? []).map((l) => l.valor * 1.15)));
  const y = (v) => y0 - (Math.min(v, yMax) / yMax) * (y0 - y1);
  const comBarras = cfg.series.some((s) => s.tipo === "barras");
  const fatia = (x1 - x0) / n;
  const xi = (i) => (comBarras ? x0 + fatia * i + fatia / 2 : n > 1 ? x0 + (i * (x1 - x0)) / (n - 1) : (x0 + x1) / 2);

  let svg = "";
  for (let v = 0; v <= yMax + 1e-9; v += passo) {
    svg += `<line class="${v === 0 ? "g-eixo" : "g-grade"}" x1="${x0}" x2="${x1}" y1="${y(v).toFixed(1)}" y2="${y(v).toFixed(1)}"/>`;
    svg += `<text class="g-rotulo y" x="${x0 - 6}" y="${(y(v) + 3.5).toFixed(1)}">${fmtEixo(v)}</text>`;
  }
  const idxRotulos = [...new Set([0, Math.round((n - 1) / 3), Math.round(((n - 1) * 2) / 3), n - 1])];
  for (const i of idxRotulos) svg += `<text class="g-rotulo x" x="${xi(i).toFixed(1)}" y="${H - 6}">${esc(cfg.pontos[i].eixo)}</text>`;

  for (const l of cfg.limiares ?? []) {
    svg += `<line class="g-limiar ${l.classe}" x1="${x0}" x2="${x1}" y1="${y(l.valor).toFixed(1)}" y2="${y(l.valor).toFixed(1)}"/>`;
    svg += `<text class="g-limiar-rotulo ${l.classe}" x="${x0 + 4}" y="${(y(l.valor) - 3).toFixed(1)}">${esc(l.rotulo)}</text>`;
  }

  for (const s of cfg.series) {
    if (s.tipo === "barras") {
      const largura = Math.min(18, fatia * 0.72);
      s.valores.forEach((v, i) => {
        if (v == null) return;
        const topo = y(v);
        svg += `<rect class="g-barra ${esc(s.classes?.[i] ?? "")}" data-i="${i}" x="${(xi(i) - largura / 2).toFixed(1)}" y="${topo.toFixed(1)}" width="${largura.toFixed(1)}" height="${Math.max(1.5, y0 - topo).toFixed(1)}" rx="2"/>`;
      });
      continue;
    }
    let d = "", aberto = false;
    s.valores.forEach((v, i) => {
      if (v == null) { aberto = false; return; }
      d += `${aberto ? "L" : "M"}${xi(i).toFixed(1)},${y(v).toFixed(1)}`;
      aberto = true;
    });
    if (s.area && s.valores.every((v) => v != null) && n > 1) {
      svg += `<path class="g-area" d="${d}L${xi(n - 1).toFixed(1)},${y0}L${xi(0).toFixed(1)},${y0}Z"/>`;
    }
    svg += `<path class="g-linha ${esc(s.classe)}" d="${d}"/>`;
    if (s.marcadores) {
      s.valores.forEach((v, i) => { if (v != null) svg += `<circle class="g-ponto" data-i="${i}" cx="${xi(i).toFixed(1)}" cy="${y(v).toFixed(1)}" r="3.2"/>`; });
    }
  }
  svg += `<line class="g-guia" x1="0" x2="0" y1="${y1}" y2="${y0}"/>`;
  svg += `<rect class="g-capta" x="${x0}" y="${y1}" width="${x1 - x0}" height="${y0 - y1}" fill="transparent"/>`;

  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" aria-hidden="true">${svg}</svg><div class="g-dica"></div>`;

  const raiz = el.querySelector("svg"), dica = el.querySelector(".g-dica"), guia = el.querySelector(".g-guia");
  const mostrar = (i) => {
    const alturaRef = cfg.series.map((s) => s.valores[i]).find((v) => v != null);
    guia.setAttribute("x1", xi(i)); guia.setAttribute("x2", xi(i)); guia.style.opacity = 1;
    raiz.querySelectorAll("[data-i]").forEach((e) => e.classList.toggle("hover", Number(e.dataset.i) === i));
    dica.textContent = cfg.pontos[i].dica;
    dica.style.left = `${Math.min(Math.max(xi(i), 70), W - 70)}px`;
    dica.style.top = `${alturaRef != null ? y(alturaRef) : y0 - 20}px`;
    dica.style.opacity = 1;
  };
  const esconder = () => {
    guia.style.opacity = 0; dica.style.opacity = 0;
    raiz.querySelectorAll("[data-i]").forEach((e) => e.classList.remove("hover"));
  };
  const maisPerto = (ev) => {
    const rel = ev.clientX - raiz.getBoundingClientRect().left;
    let melhor = 0, menor = Infinity;
    for (let i = 0; i < n; i++) { const dist = Math.abs(xi(i) - rel); if (dist < menor) { menor = dist; melhor = i; } }
    return melhor;
  };
  raiz.addEventListener("pointermove", (ev) => mostrar(maisPerto(ev)));
  raiz.addEventListener("pointerdown", (ev) => mostrar(maisPerto(ev)));
  raiz.addEventListener("pointerleave", esconder);
}

let timerResize;
window.addEventListener("resize", () => {
  clearTimeout(timerResize);
  timerResize = setTimeout(() => {
    for (const [id, redesenhar] of Object.entries(redesenhosHistorico)) if ($(id).clientWidth > 0) redesenhar();
  }, 150);
});

function tileKpi(valorHtml, rotulo, acento = false) {
  return `<div class="kpi-tile${acento ? " acento" : ""}"><b>${valorHtml}</b><span>${esc(rotulo)}</span></div>`;
}

function previstoDoModelo(bairroId) {
  const r = riscos.find((x) => x.bairro_id === bairroId);
  if (!r) return "—";
  const chance = r.prob_alto == null ? "" : ` ${Math.round(r.prob_alto * 100)}%`;
  return `<span class="selo ${esc(r.nivel_risco)}">${esc(NIVEL_LABEL[r.nivel_risco] ?? r.nivel_risco)}</span>${chance}`;
}

function desenharKpisHistorico(dados) {
  const r = dados.resumo;
  if (!r) { $("hist-kpis").innerHTML = ""; return; }
  const u = r.ultimo;
  const v = r.variacao_vs_anterior_pct;
  $("hist-kpis").innerHTML = [
    tileKpi(u.total.toLocaleString("pt-BR"), `ovos no ciclo ${u.ciclo_numero}`),
    tileKpi(v == null ? "—" : `${v > 0 ? "+" : ""}${formatarNumero(v, 1)}%`, "vs ciclo anterior", v != null && v > 50),
    tileKpi(u.media_historica == null ? "—" : formatarNumero(u.media_historica), "média histórica"),
    tileKpi(u.razao == null ? "—" : `${formatarNumero(u.razao, 2)}×`, "razão atual"),
    tileKpi(previstoDoModelo(dados.bairro.id), "risco previsto (modelo)"),
    tileKpi(r.pico.total.toLocaleString("pt-BR"), `pico (ciclo ${r.pico.ciclo_numero}, ${fmtData(r.pico.data_inicio)})`),
    tileKpi(String(r.ciclos_em_risco_alto), `ciclos que ficaram em nível alto, de ${r.ciclos_com_dado}`, r.ciclos_em_risco_alto > 0),
    tileKpi(String(dados.bairro.armadilhas_cadastradas), "armadilhas cadastradas"),
  ].join("");
}

function desenharTabelaHistorico(serie) {
  const linhas = serie
    .map((s) => `<tr>
      <td>${s.ciclo_numero}</td><td>${fmtData(s.data_inicio)}</td>
      <td class="num">${s.total.toLocaleString("pt-BR")}</td><td class="num">${s.armadilhas_coletadas}</td>
      <td class="num">${formatarNumero(s.media_por_armadilha)}</td>
      <td class="num">${s.media_historica == null ? "—" : formatarNumero(s.media_historica)}</td>
      <td class="num">${s.razao == null ? "—" : formatarNumero(s.razao, 2) + "×"}</td>
      <td><span class="selo ${esc(s.nivel_risco)}">${esc(NIVEL_LABEL[s.nivel_risco] ?? s.nivel_risco)}</span></td></tr>`)
    .reverse()
    .join("");
  $("hist-tabela").innerHTML = `<thead><tr><th>Ciclo</th><th>Início</th><th>Total</th><th>Armadilhas</th><th>Média/armadilha</th><th>Média histórica</th><th>Razão</th><th>Nível observado</th></tr></thead><tbody>${linhas}</tbody>`;
}

async function desenharHistoricoBairro() {
  popularSelectHistorico();
  const id = $("hist-bairro").value;
  if (!id) return;
  const dados = await buscarJson(`/dashboard/historico-bairro?bairro_id=${encodeURIComponent(id)}`);
  const serie = dados.serie;
  const distrito = distritosPorId[dados.bairro.distrito_id] ?? "";

  if (!serie.length) {
    $("hist-subtitulo").textContent = `${distrito} — este bairro ainda não tem coleta registrada.`;
    for (const c of ["hist-kpis", "hist-grafico-total", "hist-grafico-media", "hist-grafico-risco", "hist-legenda-total", "hist-legenda-risco", "hist-tabela"]) $(c).innerHTML = "";
    return;
  }
  $("hist-subtitulo").textContent =
    `${distrito} · ${serie.length} ciclo${serie.length > 1 ? "s" : ""} com coleta, de ${fmtData(serie[0].data_inicio)} a ${fmtData(serie[serie.length - 1].data_inicio)}.`;
  desenharKpisHistorico(dados);
  desenharTabelaHistorico(serie);

  const eixo = (s) => { const d = new Date(`${s.data_inicio}T00:00`); return `${String(d.getMonth() + 1).padStart(2, "0")}/${String(d.getFullYear()).slice(2)}`; };
  const cab = (s) => `Ciclo ${s.ciclo_numero} · ${fmtData(s.data_inicio)}`;
  const lim = dados.parametros;

  desenharGrafico("hist-grafico-total", {
    pontos: serie.map((s) => ({
      eixo: eixo(s),
      dica: `${cab(s)}\n${s.total.toLocaleString("pt-BR")} ovos em ${s.armadilhas_coletadas} armadilha${s.armadilhas_coletadas > 1 ? "s" : ""}\nMédia histórica: ${s.media_historica == null ? "indisponível" : formatarNumero(s.media_historica)}`,
    })),
    series: [
      { tipo: "linha", classe: "principal", valores: serie.map((s) => s.total), area: true, marcadores: serie.length <= 40 },
      { tipo: "linha", classe: "referencia", valores: serie.map((s) => s.media_historica) },
    ],
  });
  $("hist-legenda-total").innerHTML = `<span><i class="l-principal"></i>Total do ciclo</span><span><i class="l-referencia"></i>Média histórica (${lim.janela_ciclos} ciclos anteriores)</span>`;

  desenharGrafico("hist-grafico-media", {
    pontos: serie.map((s) => ({
      eixo: eixo(s),
      dica: `${cab(s)}\n${formatarNumero(s.media_por_armadilha)} ovos por armadilha\n(${s.armadilhas_coletadas} armadilha${s.armadilhas_coletadas > 1 ? "s" : ""} com coleta)`,
    })),
    series: [{ tipo: "linha", classe: "principal", valores: serie.map((s) => s.media_por_armadilha), area: true, marcadores: serie.length <= 40 }],
  });

  desenharGrafico("hist-grafico-risco", {
    pontos: serie.map((s) => ({
      eixo: eixo(s),
      dica:
        s.nivel_risco === "indisponivel"
          ? `${cab(s)}\nHistórico insuficiente\n(${s.ciclos_considerados} de ${lim.min_ciclos} ciclos anteriores)`
          : `${cab(s)}\nFicou em nível ${NIVEL_LABEL[s.nivel_risco].toLowerCase()}\n${s.razao == null ? "média histórica zero" : `${formatarNumero(s.razao, 2)}× a média (${formatarNumero(s.media_historica)})`}`,
    })),
    series: [{
      tipo: "barras",
      // média histórica zero (razão indefinida) mas com ovos: sobe até o teto, pois o modelo classifica como alto
      valores: serie.map((s) => (s.nivel_risco === "indisponivel" ? null : s.razao ?? (s.total > 0 ? lim.alto * 1.15 : 0))),
      classes: serie.map((s) => s.nivel_risco),
    }],
    limiares: [
      { valor: lim.medio, classe: "medio", rotulo: `médio > ${formatarNumero(lim.medio, 1)}×` },
      { valor: lim.alto, classe: "alto", rotulo: `alto > ${formatarNumero(lim.alto, 1)}×` },
    ],
  });
  $("hist-legenda-risco").innerHTML =
    `<span><i style="background:var(--alto)"></i>Alto</span><span><i style="background:var(--medio)"></i>Médio</span><span><i style="background:var(--baixo)"></i>Baixo</span>` +
    `<span>Sem barra = histórico insuficiente (menos de ${lim.min_ciclos} ciclos anteriores)</span>`;
}

$("hist-bairro").addEventListener("change", () =>
  desenharHistoricoBairro().catch((e) => mostrarStatus(`Erro no histórico do bairro. ${e.message}`, true)),
);

/* ---------- exportar relatório (PNG com marca d'água) e verificações de segurança ---------- */
$("btn-exportar").addEventListener("click", async () => {
  const botao = $("btn-exportar");
  botao.disabled = true;
  try {
    const resp = await fetch("/dashboard/exportar-relatorio.png", { credentials: "same-origin" });
    if (!resp.ok) throw new ErroApi((await resp.json().catch(() => ({}))).detail || `Erro ${resp.status}`, resp.status);
    const url = URL.createObjectURL(await resp.blob());
    const a = document.createElement("a");
    a.href = url; a.download = "risco-por-bairro.png";
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
    mostrarStatus("Relatório exportado (com marca d'água invisível).");
  } catch (err) {
    mostrarStatus(err.message, true);
  } finally {
    botao.disabled = false;
  }
});

$("btn-integridade").addEventListener("click", async () => {
  try {
    const r = await buscarJson("/auditoria/integridade");
    const q = r.quebra;
    $("integridade-resultado").innerHTML = r.ok
      ? `<div class="aviso-ok">Trilha íntegra: ${r.registros_na_cadeia} registros encadeados${r.registros_anteriores_a_cadeia ? ` (mais ${r.registros_anteriores_a_cadeia} anteriores à cadeia)` : ""}. Último: #${r.ultimo_id ?? "—"}.</div>`
      : `<div class="aviso-defasado"><b>Cadeia quebrada no registro #${q.id}.</b> ${esc(q.motivo)}</div>`;
  } catch (err) {
    mostrarStatus(err.message, true);
  }
});

$("form-marca").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const arquivo = $("marca-arquivo").files[0];
  if (!arquivo) return;
  const corpo = new FormData();
  corpo.append("arquivo", arquivo);
  try {
    const r = await buscarJson("/auditoria/verificar-marca", { method: "POST", body: corpo });
    if (!r.encontrada) {
      $("marca-resultado").innerHTML = '<div class="aviso-defasado">Nenhuma marca válida neste arquivo (não foi gerado por este sistema, foi editado, recomprimido ou veio de um print).</div>';
      return;
    }
    const d = r.dados;
    $("marca-resultado").innerHTML = `<div class="aviso-ok">Marca válida. Exportado por <b>${esc(d.n)}</b> (usuário #${d.u}) em ${esc(d.t)}, base ${esc(d.b)}. ` +
      `${r.registrada_na_auditoria ? "Confere com a trilha de auditoria." : "Atenção: não há registro correspondente na auditoria."}</div>`;
  } catch (err) {
    mostrarStatus(err.message, true);
  }
});

/* ---------- modelo de risco (machine learning) ---------- */
const pct = (v) => `${Math.round(v * 100)}%`;
const dec2 = (v) => formatarNumero(v, 2);
const NOME_VARIAVEL = {
  lag1: "Ovos no último ciclo", lag2: "Ovos no penúltimo ciclo", media_movel_3: "Média dos 3 últimos ciclos",
  tendencia: "Subindo ou descendo", lag1_rel: "Último ciclo ÷ média do bairro", mm3_rel: "Média de 3 ÷ média do bairro",
  media_6: "Média dos 6 últimos ciclos", mes: "Mês do ano",
};

async function desenharModeloRisco() {
  let r;
  try {
    r = await buscarJson("/dashboard/modelo-risco");
  } catch (err) {
    $("ml-resumo").textContent = `Não foi possível carregar o modelo agora. ${err.message}`;
    return;
  }
  const d = r.dados, a = r.avaliacao;
  $("ml-resumo").textContent = d.treinado
    ? `${r.algoritmo}. Aprendeu com ${d.exemplos} exemplos de ${d.bairros_com_historico} bairros (${d.ciclos} ciclos no sistema). ` +
      `Exemplos por nível: ${["baixo", "medio", "alto"].map((n) => `${NIVEL_LABEL[n].toLowerCase()} ${d.distribuicao_classes[n] ?? 0}`).join(" · ")}.`
    : `${r.algoritmo}. Ainda não foi treinado.`;
  $("ml-avisos").innerHTML = r.avisos.map((t) => `<div class="aviso-defasado">${esc(t)}</div>`).join("");

  if (a.disponivel) {
    $("ml-validacao-texto").textContent =
      `Nos últimos ciclos, o modelo previu ${a.previsoes} vezes usando só o que já tinha acontecido; ${a.ciclos_de_alto_real} delas terminaram em risco alto de verdade.`;
    $("ml-validacao").innerHTML = [
      tileKpi(pct(a.acerto_geral), "acerto nos 3 níveis"),
      tileKpi(pct(a.recall_alto), "dos riscos altos, quantos ele avisou"),
      tileKpi(pct(a.precisao_alto), "dos avisos de alto, quantos eram"),
      tileKpi(a.auc_alto == null ? "—" : dec2(a.auc_alto), "AUC (1 = perfeito, 0,5 = acaso)"),
    ].join("");
  } else {
    $("ml-validacao-texto").textContent = a.motivo || "Ainda sem validação.";
    $("ml-validacao").innerHTML = "";
  }

  const imp = Object.entries(r.importancias).sort((x, y) => y[1] - x[1]);
  const maior = imp.length ? imp[0][1] : 1;
  $("ml-importancias").innerHTML = imp.map(([nome, v]) =>
    `<div class="barra-h-linha"><span class="barra-h-rotulo" title="${esc(NOME_VARIAVEL[nome] ?? nome)}">${esc(NOME_VARIAVEL[nome] ?? nome)}</span>` +
    `<span class="barra-h-trilho"><span class="barra-h-preenchido" style="width:${Math.max(2, (v / maior) * 100)}%;background:var(--mata-2)"></span></span>` +
    `<span class="barra-h-valor">${pct(v)}</span></div>`).join("") || '<p class="vazio">Sem dados.</p>';
}

async function carregarIndicadores() {
  indicadoresCarregados = true;
  popularSelectHistorico();
  await desenharKpisIndicadores();
  desenharModeloRisco().catch(() => {}); // pode demorar na 1ª vez: não segura o resto da tela
  await Promise.all([
    desenharHistoricoBairro(),
    desenharTendencia(),
    desenharDistribuicaoRisco(),
    desenharComparacaoEDistritosERanking(),
    desenharAlertasPorStatus(),
  ]);
}

document.querySelector('nav [data-aba="indicadores"]').addEventListener("click", () =>
  carregarIndicadores().catch((e) => mostrarStatus(`Erro ao carregar indicadores. ${e.message}`, true)),
);
$("indicadores-distrito").addEventListener("change", () =>
  desenharTendencia().catch((e) => mostrarStatus(`Erro na tendência. ${e.message}`, true)),
);

/* ---------- geral ---------- */
async function atualizarTudo() {
  await carregarRisco();
  const alertas = await carregarAlertas();
  atualizarKpis(alertas);
  if (geo) desenharMapa().catch(() => {});
  if (indicadoresCarregados) carregarIndicadores().catch(() => {});
}

$("btn-recalcular").addEventListener("click", async () => {
  const botao = $("btn-recalcular");
  botao.disabled = true;
  botao.classList.add("girando");
  try {
    const resultado = await buscarJson("/previsao/recalcular", { method: "POST" });
    await atualizarTudo();
    mostrarStatus(`Risco recalculado para ${resultado.bairros_recalculados} bairro(s).`);
  } catch (err) {
    mostrarStatus(`Erro ao recalcular. ${err.message}`, true);
  } finally {
    botao.disabled = false;
    botao.classList.remove("girando");
  }
});

$("filtro-distrito").addEventListener("change", async () => atualizarKpis(await carregarAlertas()));

/* ---------- coleta ---------- */
$("coleta-bairro").addEventListener("change", armadilhasDoBairro);
$("menos").addEventListener("click", () => { const i = $("coleta-contagem"); i.value = Math.max(0, Number(i.value) - 1); });
$("mais").addEventListener("click", () => { const i = $("coleta-contagem"); i.value = Number(i.value) + 1; });

$("form-coleta").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const registro = {
    armadilha_codigo: $("coleta-armadilha").value,
    ciclo_numero: Number($("coleta-ciclo").value),
    contagem_ovos: Number($("coleta-contagem").value),
  };
  const botao = $("btn-registrar");
  botao.disabled = true;
  try {
    await buscarJson("/coleta/registros", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(registro),
    });
    mostrarStatus(`Coleta salva: ${registro.contagem_ovos} ovos. Toque em ↻ para atualizar o risco.`);
    $("coleta-contagem").value = 0;
  } catch (err) {
    mostrarStatus(`Não foi possível salvar a coleta. ${err.message}`, true);
  } finally {
    botao.disabled = false;
  }
});

/* ---------- coleta: nova análise (ciclo) ---------- */
function atualizarSugestaoCiclo() {
  const ultimo = ciclosGlobal.reduce((a, c) => (c.numero > a.numero ? c : a), { numero: 0, data_inicio: null });
  $("ciclo-sugestao").textContent = `(próximo: ${ultimo.numero + 1})`;
  if (ultimo.data_inicio) $("ciclo-inicio").min = ultimo.data_inicio; // dica do próprio seletor de data
}

$("form-ciclo").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const corpo = { data_inicio: $("ciclo-inicio").value, data_fim: $("ciclo-fim").value };
  if ($("ciclo-numero").value) corpo.numero = Number($("ciclo-numero").value);
  const botao = $("btn-criar-ciclo");
  botao.disabled = true;
  try {
    const c = await buscarJson("/coleta/ciclos", { method: "POST", headers: JSON_CABECALHO, body: JSON.stringify(corpo) });
    mostrarStatus(`Ciclo ${c.numero} criado (${fmtData(c.data_inicio)} a ${fmtData(c.data_fim)}). Agora lance as coletas ou importe uma planilha.`);
    $("form-ciclo").reset();
    await carregarReferencias();
    atualizarSugestaoCiclo();
  } catch (err) {
    mostrarStatus(err.message, true);
  } finally {
    botao.disabled = false;
  }
});

/* ---------- coleta: importar planilha ---------- */
const UPLOAD_MAX = 5 * 1024 * 1024;

function formularioDeImportacao(simular) {
  const f = new FormData(); // sem Content-Type manual: o navegador monta o multipart com o boundary certo
  f.append("arquivo", $("importar-arquivo").files[0]);
  if ($("importar-inicio").value) f.append("data_inicio", $("importar-inicio").value);
  if ($("importar-fim").value) f.append("data_fim", $("importar-fim").value);
  f.append("simular", simular ? "true" : "false");
  return f;
}

function limparResultadoImportacao() {
  $("importar-resultado").innerHTML = "";
  $("btn-confirmar-importacao").hidden = true;
}
["importar-arquivo", "importar-inicio", "importar-fim"].forEach((id) => $(id).addEventListener("change", limparResultadoImportacao));

function desenharResultadoImportacao(r) {
  const classe = r.total_erros ? "erro" : r.aplicado ? "ok" : "";
  const titulo = r.aplicado ? "Importação concluída" : r.total_erros ? "Há erros — nada foi gravado" : "Simulação: tudo certo para gravar";
  const ciclos = r.ciclos
    .map((c) => `<li>Ciclo <b>${c.numero}</b> ${c.novo ? "(novo)" : "(já existia)"}: ${fmtData(c.data_inicio)} a ${fmtData(c.data_fim)} — ${c.coletas_novas} coleta${c.coletas_novas === 1 ? "" : "s"} nova${c.coletas_novas === 1 ? "" : "s"}, ${c.coletas_atualizadas} atualizada${c.coletas_atualizadas === 1 ? "" : "s"}</li>`)
    .join("");
  const novos = [];
  if (r.total_armadilhas_novas) novos.push(`${r.total_armadilhas_novas} armadilha${r.total_armadilhas_novas === 1 ? "" : "s"} nova${r.total_armadilhas_novas === 1 ? "" : "s"}`);
  if (r.bairros_novos.length) novos.push(`bairro${r.bairros_novos.length === 1 ? "" : "s"} novo${r.bairros_novos.length === 1 ? "" : "s"}: ${r.bairros_novos.map((b) => esc(b.nome)).join(", ")}`);
  if (r.distritos_novos.length) novos.push(`distrito${r.distritos_novos.length === 1 ? "" : "s"} novo${r.distritos_novos.length === 1 ? "" : "s"}: ${r.distritos_novos.map((d) => esc(d)).join(", ")}`);
  const avisos = r.avisos.map((a) => `<li class="linha-aviso">${esc(a)}</li>`).join("");
  const erros = r.erros.slice(0, 20).map((e) => `<li class="linha-erro">${e.linha ? `Linha ${e.linha}: ` : ""}${esc(e.mensagem)}</li>`).join("");
  const maisErros = r.total_erros > 20 ? `<li class="linha-erro">… e mais ${r.total_erros - 20} erro(s).</li>` : "";

  $("importar-resultado").innerHTML = `
    <div class="resultado ${classe}">
      <h4>${titulo}</h4>
      <p>${r.linhas_lidas} linha${r.linhas_lidas === 1 ? "" : "s"} lida${r.linhas_lidas === 1 ? "" : "s"} · ${r.coletas_a_gravar} coleta${r.coletas_a_gravar === 1 ? "" : "s"} a gravar${r.linhas_ignoradas_sem_contagem ? ` · ${r.linhas_ignoradas_sem_contagem} sem contagem (ignorada${r.linhas_ignoradas_sem_contagem === 1 ? "" : "s"})` : ""}</p>
      ${ciclos ? `<ul>${ciclos}</ul>` : ""}
      ${novos.length ? `<p>Serão cadastrados: ${novos.join(" · ")}.</p>` : ""}
      ${avisos ? `<ul>${avisos}</ul>` : ""}
      ${erros ? `<ul>${erros}${maisErros}</ul>` : ""}
    </div>`;
}

$("form-importar").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const arquivo = $("importar-arquivo").files[0];
  if (!arquivo) return;
  if (arquivo.size > UPLOAD_MAX) { mostrarStatus("O arquivo passa de 5 MB.", true); return; }
  const botao = $("btn-simular");
  botao.disabled = true;
  limparResultadoImportacao();
  try {
    const r = await buscarJson("/coleta/importar", { method: "POST", body: formularioDeImportacao(true) });
    desenharResultadoImportacao(r);
    $("btn-confirmar-importacao").hidden = !(r.total_erros === 0 && r.coletas_a_gravar > 0);
  } catch (err) {
    $("importar-resultado").innerHTML = `<div class="resultado erro"><h4>Não foi possível ler a planilha</h4><p>${esc(err.message)}</p></div>`;
  } finally {
    botao.disabled = false;
  }
});

$("btn-confirmar-importacao").addEventListener("click", async () => {
  if (!confirm("Gravar esta análise no banco de dados? Esta ação fica registrada na auditoria.")) return;
  const botao = $("btn-confirmar-importacao");
  botao.disabled = true;
  try {
    const r = await buscarJson("/coleta/importar", { method: "POST", body: formularioDeImportacao(false) });
    desenharResultadoImportacao(r);
    botao.hidden = true;
    if (r.aplicado) {
      await carregarReferencias();
      atualizarSugestaoCiclo();
      if (temPermissao("risco:recalcular")) await buscarJson("/previsao/recalcular", { method: "POST" });
      await atualizarTudo();
      mostrarStatus(temPermissao("risco:recalcular") ? "Análise importada e risco recalculado." : "Análise importada.");
      $("importar-arquivo").value = "";
    }
  } catch (err) {
    mostrarStatus(err.message, true);
  } finally {
    botao.disabled = false;
  }
});

document.querySelector('nav [data-aba="coleta"]').addEventListener("click", atualizarSugestaoCiclo);

/* ---------- administração (usuários e auditoria) ---------- */
const PAPEIS = ["admin", "analista", "supervisor", "agente", "gestor"];
const ACOES_AUDITORIA = [
  "relatorio_exportado", "marca_verificada", "mfa_reautenticado", "base_alterada", "login", "login_senha_ok", "mfa_ativada", "mfa_falha", "mfa_codigo_recuperacao_usado", "mfa_redefinida", "login_falha", "login_bloqueado", "conta_bloqueada", "login_taxa_excedida", "logout", "senha_trocada",
  "senha_troca_falha", "acesso_negado", "usuario_criado", "usuario_alterado", "senha_redefinida", "usuario_desbloqueado",
  "coleta_registrada", "ciclo_criado", "importacao_simulada", "importacao_aplicada", "risco_recalculado", "alerta_status",
];

function atualizarCampoDistritoUsuario() {
  $("usr-distrito-rotulo").hidden = $("usr-papel").value !== "supervisor";
}

function popularAdmin() {
  if ($("usr-papel").options.length) return;
  preencher($("usr-papel"), PAPEIS, (p) => p, (p) => p);
  $("usr-papel").value = "gestor"; // começa pelo menor privilégio
  $("usr-distrito").innerHTML = '<option value="">Todos os distritos</option>' + distritosLista.map((d) => `<option value="${d.id}">${esc(d.nome)}</option>`).join("");
  $("aud-acao").insertAdjacentHTML("beforeend", ACOES_AUDITORIA.map((a) => `<option value="${a}">${a}</option>`).join(""));
  atualizarCampoDistritoUsuario();
}
$("usr-papel").addEventListener("change", atualizarCampoDistritoUsuario);

async function carregarUsuarios() {
  const usuarios = await buscarJson("/usuarios");
  const opcoesPapel = (atual) => PAPEIS.map((p) => `<option value="${p}"${p === atual ? " selected" : ""}>${p}</option>`).join("");
  const opcoesDistrito = (atual) =>
    '<option value="">todos</option>' + distritosLista.map((d) => `<option value="${d.id}"${d.id === atual ? " selected" : ""}>${esc(d.nome)}</option>`).join("");

  const linhas = usuarios.map((u) => {
    const eu = u.id === sessao.id;
    const situacao = [u.ativo ? "ativo" : "<b>desativado</b>", u.bloqueado ? "bloqueado" : "", u.troca_senha_obrigatoria ? "senha temporária" : "", u.mfa_ativo ? "2 etapas ativa" : "2 etapas pendente"].filter(Boolean).join(" · ");
    return `<tr>
      <td><b>${esc(u.username)}</b>${eu ? " (você)" : ""}</td>
      <td>${esc(u.nome)}</td>
      <td><select class="mini" data-papel-de="${u.id}"${eu ? " disabled" : ""}>${opcoesPapel(u.papel)}</select></td>
      <td>${u.papel === "supervisor" ? `<select class="mini" data-distrito-de="${u.id}">${opcoesDistrito(u.distrito_id)}</select>` : "—"}</td>
      <td>${situacao}</td>
      <td>${u.ultimo_login_em ? esc(fmtDataHora(u.ultimo_login_em)) : "nunca"}</td>
      <td>${eu ? "" : `<button class="mini${u.ativo ? " perigo" : ""}" data-alternar="${u.id}" data-ativo="${u.ativo}">${u.ativo ? "Desativar" : "Reativar"}</button>
        <button class="mini" data-redefinir="${u.id}" data-nome="${esc(u.username)}">Redefinir senha</button>
        ${u.mfa_ativo ? `<button class="mini" data-redefinir-mfa="${u.id}" data-nome="${esc(u.username)}">Redefinir 2 etapas</button>` : ""}
        ${u.bloqueado ? `<button class="mini" data-desbloquear="${u.id}">Desbloquear</button>` : ""}`}</td>
    </tr>`;
  }).join("");
  $("tabela-usuarios").innerHTML = `<thead><tr><th>Usuário</th><th>Nome</th><th>Perfil</th><th>Distrito</th><th>Situação</th><th>Último acesso</th><th>Ações</th></tr></thead><tbody>${linhas}</tbody>`;
}

async function carregarAuditoria() {
  const acao = $("aud-acao").value;
  const lista = await buscarJson(`/auditoria?limite=100${acao ? `&acao=${encodeURIComponent(acao)}` : ""}`);
  const linhas = lista.map((a) => `<tr class="${a.sucesso ? "" : "falha"}">
      <td>${esc(fmtDataHora(a.em))}</td><td>${esc(a.username ?? "—")}</td><td>${esc(a.acao)}</td>
      <td class="detalhe">${esc([a.entidade ? `${a.entidade}${a.entidade_id ? ` #${a.entidade_id}` : ""}` : "", a.detalhe ?? ""].filter(Boolean).join(" · "))}</td>
      <td>${esc(a.ip ?? "")}</td></tr>`).join("");
  $("tabela-auditoria").innerHTML = `<thead><tr><th>Quando</th><th>Quem</th><th>Ação</th><th>Detalhe</th><th>IP</th></tr></thead><tbody>${linhas || '<tr><td colspan="5">Nada registrado.</td></tr>'}</tbody>`;
}

async function carregarAdmin() {
  popularAdmin();
  await Promise.all([carregarUsuarios(), carregarAuditoria()]);
}

async function alterarUsuario(id, mudancas) {
  try {
    await buscarJson(`/usuarios/${id}`, { method: "PATCH", headers: JSON_CABECALHO, body: JSON.stringify(mudancas) });
    mostrarStatus("Usuário atualizado. As sessões dele foram encerradas.");
  } catch (err) {
    mostrarStatus(err.message, true);
  }
  await carregarAdmin();
}

function mostrarSenhaTemporaria(quem, senha) {
  $("usr-senha-quem").textContent = quem;
  $("usr-senha-valor").textContent = senha;
  $("usr-senha-caixa").hidden = false;
}

$("usr-senha-fechar").addEventListener("click", () => {
  $("usr-senha-valor").textContent = "";
  $("usr-senha-caixa").hidden = true;
});

$("form-usuario").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const papel = $("usr-papel").value;
  const corpo = { username: $("usr-username").value, nome: $("usr-nome").value, papel };
  if (papel === "supervisor" && $("usr-distrito").value) corpo.distrito_id = Number($("usr-distrito").value);
  try {
    const r = await buscarJson("/usuarios", { method: "POST", headers: JSON_CABECALHO, body: JSON.stringify(corpo) });
    mostrarSenhaTemporaria(r.usuario.username, r.senha_temporaria);
    $("form-usuario").reset();
    $("usr-papel").value = "gestor";
    atualizarCampoDistritoUsuario();
    await carregarAdmin();
  } catch (err) {
    mostrarStatus(err.message, true);
  }
});

$("tabela-usuarios").addEventListener("change", (ev) => {
  const papel = ev.target.dataset.papelDe, distrito = ev.target.dataset.distritoDe;
  if (papel) alterarUsuario(papel, { papel: ev.target.value });
  else if (distrito) alterarUsuario(distrito, { distrito_id: ev.target.value ? Number(ev.target.value) : null });
});

$("tabela-usuarios").addEventListener("click", async (ev) => {
  const b = ev.target.closest("button");
  if (!b) return;
  if (b.dataset.alternar) {
    const desativar = b.dataset.ativo === "true";
    if (!confirm(desativar ? "Desativar este usuário? Ele perde o acesso na hora." : "Reativar este usuário?")) return;
    alterarUsuario(b.dataset.alternar, { ativo: !desativar });
  } else if (b.dataset.redefinir) {
    if (!confirm(`Gerar uma senha temporária nova para ${b.dataset.nome}? As sessões abertas dele serão encerradas.`)) return;
    try {
      const r = await buscarJson(`/usuarios/${b.dataset.redefinir}/redefinir-senha`, { method: "POST" });
      mostrarSenhaTemporaria(b.dataset.nome, r.senha_temporaria);
      await carregarAdmin();
    } catch (err) {
      mostrarStatus(err.message, true);
    }
  } else if (b.dataset.redefinirMfa) {
    if (!confirm(`Apagar a verificação em duas etapas de ${b.dataset.nome}? Use só se a pessoa perdeu o celular E os códigos de recuperação. Ela cadastra de novo no próximo acesso e as sessões abertas serão encerradas.`)) return;
    try {
      await buscarJson(`/usuarios/${b.dataset.redefinirMfa}/redefinir-mfa`, { method: "POST" });
      mostrarStatus("Verificação em duas etapas redefinida.");
      await carregarAdmin();
    } catch (err) {
      mostrarStatus(err.message, true);
    }
  } else if (b.dataset.desbloquear) {
    try {
      await buscarJson(`/usuarios/${b.dataset.desbloquear}/desbloquear`, { method: "POST" });
      mostrarStatus("Conta desbloqueada.");
      await carregarAdmin();
    } catch (err) {
      mostrarStatus(err.message, true);
    }
  }
});

$("aud-atualizar").addEventListener("click", () => carregarAuditoria().catch((e) => mostrarStatus(e.message, true)));
$("aud-acao").addEventListener("change", () => carregarAuditoria().catch((e) => mostrarStatus(e.message, true)));
document.querySelector('nav [data-aba="admin"]').addEventListener("click", () =>
  carregarAdmin().catch((e) => mostrarStatus(`Erro ao carregar a administração. ${e.message}`, true)),
);

/* ---------- início: confirma a sessão ANTES de buscar qualquer dado ---------- */
(async function iniciar() {
  if (!(await carregarSessao())) return;
  try {
    await carregarReferencias();
    atualizarSugestaoCiclo();
    await atualizarTudo();
  } catch (err) {
    mostrarStatus(`Erro ao carregar dados. ${err.message}`, true);
  }
})();
