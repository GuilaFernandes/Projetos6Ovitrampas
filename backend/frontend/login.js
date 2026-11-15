// Tela de login. Independente do app.js (nada de dado é carregado aqui).
// Toda mensagem vinda do servidor entra na página via textContent -- nunca innerHTML.
const $ = (id) => document.getElementById(id);

let csrfToken = null;

function mostrarErro(elemento, mensagem) {
  elemento.textContent = mensagem;
  elemento.hidden = !mensagem;
}

async function chamar(caminho, corpo) {
  const cabecalhos = { "Content-Type": "application/json" };
  if (csrfToken) cabecalhos["X-CSRF-Token"] = csrfToken;
  const resp = await fetch(caminho, { method: "POST", headers: cabecalhos, body: JSON.stringify(corpo ?? {}), credentials: "same-origin" });
  let json = null;
  try { json = await resp.json(); } catch { /* corpo vazio */ }
  if (!resp.ok) {
    const detalhe = json && typeof json.detail === "string" ? json.detail : "Não foi possível concluir. Tente de novo.";
    const erro = new Error(detalhe);
    erro.status = resp.status;
    throw erro;
  }
  return json;
}

const TELAS = ["form-login", "form-mfa-config", "form-mfa-verificar", "mfa-codigos", "form-troca"];

function mostrarTela(id) {
  for (const t of TELAS) $(t).hidden = t !== id;
}

function mostrarTroca() {
  mostrarTela("form-troca");
  $("troca-atual").focus();
}

function entrarNoApp() {
  location.replace("/");
}

// Depois da 2ª etapa a sessão já é completa: só falta, se for o caso, a troca de senha obrigatória.
async function seguirParaOApp() {
  try {
    const resp = await fetch("/auth/me", { credentials: "same-origin" });
    if (resp.ok) {
      const me = await resp.json();
      csrfToken = me.csrf_token;
      if (me.troca_senha_obrigatoria) { mostrarTroca(); return; }
    }
  } catch { /* segue pro app; ele mesmo confere a sessão */ }
  entrarNoApp();
}

// QR code desenhado como UM caminho SVG (sem imagem externa, sem script inline: compatível com a CSP).
function desenharQr(linhas) {
  const n = linhas.length, margem = 4, tam = n + margem * 2;
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", `0 0 ${tam} ${tam}`);
  svg.setAttribute("shape-rendering", "crispEdges");
  const fundo = document.createElementNS(ns, "rect");
  fundo.setAttribute("width", tam); fundo.setAttribute("height", tam); fundo.setAttribute("fill", "#fff");
  svg.appendChild(fundo);
  let d = "";
  linhas.forEach((linha, y) => {
    for (let x = 0; x < n; x++) if (linha[x] === "1") d += `M${x + margem} ${y + margem}h1v1h-1z`;
  });
  const caminho = document.createElementNS(ns, "path");
  caminho.setAttribute("d", d); caminho.setAttribute("fill", "#000");
  svg.appendChild(caminho);
  $("mfa-qr").replaceChildren(svg);
}

async function abrirCadastroMfa() {
  const dados = await chamar("/auth/mfa/iniciar");
  desenharQr(dados.qr);
  $("mfa-segredo").textContent = dados.segredo.replace(/(.{4})/g, "$1 ").trim();
  $("mfa-config-codigo").value = "";
  mostrarTela("form-mfa-config");
  $("mfa-config-codigo").focus();
}

$("form-login").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  mostrarErro($("login-erro"), "");
  const botao = $("login-enviar");
  botao.disabled = true;
  try {
    const r = await chamar("/auth/login", { username: $("login-usuario").value, senha: $("login-senha").value });
    csrfToken = r.csrf_token;
    $("login-senha").value = "";
    if (r.mfa_etapa === "configurar") {
      await abrirCadastroMfa();
    } else {
      $("mfa-codigo").value = "";
      mostrarTela("form-mfa-verificar");
      $("mfa-codigo").focus();
    }
  } catch (erro) {
    mostrarErro($("login-erro"), erro.message);
    $("login-senha").value = "";
    $("login-senha").focus();
  } finally {
    botao.disabled = false;
  }
});

$("form-mfa-config").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  mostrarErro($("mfa-config-erro"), "");
  const botao = $("mfa-config-enviar");
  botao.disabled = true;
  try {
    const r = await chamar("/auth/mfa/confirmar", { codigo: $("mfa-config-codigo").value });
    csrfToken = r.csrf_token;
    $("mfa-codigos-lista").textContent = (r.codigos_recuperacao || []).join("\n");
    $("mfa-guardei").checked = false;
    $("mfa-continuar").disabled = true;
    mostrarTela("mfa-codigos");
  } catch (erro) {
    mostrarErro($("mfa-config-erro"), erro.message);
    $("mfa-config-codigo").value = "";
    $("mfa-config-codigo").focus();
  } finally {
    botao.disabled = false;
  }
});

$("form-mfa-verificar").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  mostrarErro($("mfa-erro"), "");
  const botao = $("mfa-enviar");
  botao.disabled = true;
  try {
    const r = await chamar("/auth/mfa/verificar", { codigo: $("mfa-codigo").value });
    csrfToken = r.csrf_token;
    await seguirParaOApp();
  } catch (erro) {
    mostrarErro($("mfa-erro"), erro.message);
    $("mfa-codigo").value = "";
    $("mfa-codigo").focus();
  } finally {
    botao.disabled = false;
  }
});

$("mfa-guardei").addEventListener("change", () => { $("mfa-continuar").disabled = !$("mfa-guardei").checked; });
$("mfa-continuar").addEventListener("click", () => {
  $("mfa-codigos-lista").textContent = ""; // não deixa os códigos parados na página
  seguirParaOApp();
});

async function cancelarLogin() {
  try { await chamar("/auth/logout"); } catch { /* sessão já inválida */ }
  location.replace("/login.html");
}
$("mfa-config-sair").addEventListener("click", cancelarLogin);
$("mfa-sair").addEventListener("click", cancelarLogin);

$("form-troca").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  mostrarErro($("troca-erro"), "");
  if ($("troca-nova").value !== $("troca-repete").value) {
    mostrarErro($("troca-erro"), "As duas senhas novas não são iguais.");
    return;
  }
  const botao = $("troca-enviar");
  botao.disabled = true;
  try {
    await chamar("/auth/trocar-senha", { senha_atual: $("troca-atual").value, nova_senha: $("troca-nova").value });
    entrarNoApp();
  } catch (erro) {
    mostrarErro($("troca-erro"), erro.message);
  } finally {
    botao.disabled = false;
  }
});

$("troca-sair").addEventListener("click", async () => {
  try { await chamar("/auth/logout"); } catch { /* sessão já inválida */ }
  location.replace("/login.html");
});

// Já tem sessão? Vai direto pro app (ou pra troca de senha obrigatória).
(async function verificarSessao() {
  try {
    const resp = await fetch("/auth/me", { credentials: "same-origin" });
    if (!resp.ok) return;
    const me = await resp.json();
    csrfToken = me.csrf_token;
    if (me.troca_senha_obrigatoria) mostrarTroca();
    else entrarNoApp();
  } catch { /* fica na tela de login */ }
})();
