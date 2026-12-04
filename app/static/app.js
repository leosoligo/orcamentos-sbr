// Busca ao digitar, copiar para a área de transferência e expandir subcomposições.
(() => {
  const form = document.getElementById("busca");
  const alvo = document.getElementById("resultados");

  // ---------- busca ao vivo
  if (form && alvo) {
    const q = form.elements.q;
    let timer, ultimo = "", ctrl;

    const params = () => {
      const p = new URLSearchParams();
      for (const [k, v] of new FormData(form)) if (v && !(k === "pagina" && v === "1")) p.set(k, v);
      return p;
    };

    const buscar = async () => {
      const p = params();
      const qs = p.toString();
      if (qs === ultimo) return;
      ultimo = qs;
      ctrl?.abort();
      ctrl = new AbortController();
      try {
        const r = await fetch(B + "/buscar?" + qs, { signal: ctrl.signal });
        alvo.innerHTML = await r.text();
        history.replaceState(null, "", qs ? B + "/pesquisa?" + qs : B + "/pesquisa");
      } catch (e) { if (e.name !== "AbortError") console.error(e); }
    };

    const agendar = (ms = 200) => { clearTimeout(timer); timer = setTimeout(buscar, ms); };
    const reiniciarPagina = () => { form.elements.pagina.value = "1"; };

    q.addEventListener("input", () => { reiniciarPagina(); agendar(); });
    form.addEventListener("change", () => { reiniciarPagina(); agendar(0); });
    form.addEventListener("submit", (e) => { e.preventDefault(); q.blur(); agendar(0); });
    alvo.addEventListener("click", (e) => {
      const b = e.target.closest("[data-pagina]");
      if (!b) return;
      form.elements.pagina.value = b.dataset.pagina;
      buscar().then(() => form.scrollIntoView({ behavior: "smooth" }));
    });
    ultimo = params().toString();

    document.addEventListener("keydown", (e) => {
      if (e.key === "/" && document.activeElement !== q && !/INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName)) {
        e.preventDefault(); q.focus(); q.select();
      } else if (e.key === "Escape" && document.activeElement === q) {
        q.value = ""; agendar(0);
      }
    });
  }

  // ---------- copiar (fallback para http sem contexto seguro, ex.: acesso via Tailscale)
  const toast = (msg) => {
    const t = document.getElementById("toast");
    t.textContent = msg; t.classList.add("on");
    clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.remove("on"), 1600);
  };
  window.toast = toast;
  const copiar = async (texto) => {
    try {
      if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(texto); return true; }
    } catch { /* usa o fallback */ }
    const ta = document.createElement("textarea");
    ta.value = texto; ta.setAttribute("readonly", ""); ta.style.position = "fixed"; ta.style.opacity = "0";
    document.body.appendChild(ta); ta.select();
    const ok = document.execCommand("copy");
    ta.remove();
    return ok;
  };
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-copy]");
    if (!b) return;
    e.preventDefault();
    toast((await copiar(b.dataset.copy)) ? "Copiado — cole no Excel" : "Não foi possível copiar");
  });

  // ---------- utilitários
  const post = async (url, dados) => {
    const fd = new FormData();
    for (const [k, v] of Object.entries(dados || {})) fd.append(k, v);
    const r = await fetch(url, { method: "POST", body: fd });
    if (!r.ok) throw new Error(await r.text());
    return r.headers.get("content-type")?.includes("json") ? r.json() : r.text();
  };
  const lerNum = (s) => {
    s = String(s ?? "").trim();
    if (!s) return NaN;
    if (s.includes(",")) s = s.replace(/\./g, "").replace(",", ".");
    return parseFloat(s);
  };
  const brl = (v) => v.toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

  // ---------- adicionar à cesta / favoritar
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-cesta], [data-favorito]");
    if (!b) return;
    e.preventDefault();
    const [tipo, item_id] = (b.dataset.cesta || b.dataset.favorito).split(":");
    try {
      if (b.dataset.cesta) {
        const r = await post(B + "/cesta/adicionar", { tipo, item_id });
        document.getElementById("cesta-n").textContent = r.n;
        toast(`Adicionado a “${r.nome}”`);
      } else {
        const r = await post(B + "/favorito", { tipo, item_id });
        b.setAttribute("aria-pressed", r.favorito);
        toast(r.favorito ? "Adicionado aos favoritos" : "Removido dos favoritos");
      }
    } catch { toast("Erro — tente novamente"); }
  });

  // ---------- página da cesta
  const cesta = document.getElementById("cesta");
  if (cesta) {
    const recalcular = () => {
      const bdi = (lerNum(cesta.querySelector("[data-bdi]").value) || 0) / 100;
      let soma = 0, somaBdi = 0;
      cesta.querySelectorAll("tr[data-item]").forEach((tr, k) => {
        tr.querySelector(".ordem").textContent = k + 1;
        const q = lerNum(tr.querySelector("[name=quantidade]").value) || 0;
        const p = lerNum(tr.querySelector("[name=preco]").value);
        const cel = tr.querySelector("[data-total]");
        if (isNaN(p)) { cel.textContent = "—"; return; }
        const pBdi = Math.round(p * (1 + bdi) * 100) / 100;
        soma += Math.round(q * p * 100) / 100;
        somaBdi += Math.round(q * pBdi * 100) / 100;
        cel.textContent = brl(Math.round(q * pBdi * 100) / 100);
      });
      cesta.querySelector("[data-soma]") && (cesta.querySelector("[data-soma]").textContent = "R$ " + brl(soma));
      cesta.querySelector("[data-soma-bdi]") && (cesta.querySelector("[data-soma-bdi]").textContent = "R$ " + brl(somaBdi));
    };
    cesta.addEventListener("input", recalcular);
    cesta.addEventListener("change", async (e) => {
      const i = e.target.closest("[data-salvar]");
      if (!i) return;
      try { await post(i.dataset.salvar, { [i.name]: i.value }); toast("Salvo"); }
      catch { toast("Erro ao salvar"); }
    });
    cesta.addEventListener("click", async (e) => {
      const b = e.target.closest("[data-mover], [data-remover]");
      if (!b) return;
      const tr = b.closest("tr");
      const id = tr.dataset.item;
      if (b.hasAttribute("data-remover")) {
        await post(`${B}/cesta/item/${id}/remover`);
        tr.remove();
        const n = document.getElementById("cesta-n");
        n.textContent = Math.max(0, (+n.textContent || 1) - 1);
      } else {
        const dir = +b.dataset.mover;
        const viz = dir < 0 ? tr.previousElementSibling : tr.nextElementSibling;
        if (!viz) return;
        await post(`${B}/cesta/item/${id}/mover`, { direcao: dir });
        dir < 0 ? viz.before(tr) : viz.after(tr);
      }
      recalcular();
    });
    recalcular();
  }

  // ---------- acompanhamento da importação
  const st = document.getElementById("status-importacao");
  if (st && st.dataset.rodando === "true") {
    const timer = setInterval(async () => {
      const s = await (await fetch(B + "/importar/status")).json();
      const pre = st.querySelector(".log");
      if (pre) pre.textContent = s.log.join("\n");
      if (!s.rodando) { clearInterval(timer); setTimeout(() => location.reload(), 800); }
    }, 1000);
  }

  // ---------- calculadora de custo em função da distância (SETOP transporte: "aX + b")
  document.querySelectorAll("[data-formula]").forEach((box) => {
    const m = box.dataset.formula.match(/([\d.,]+)\s*X\s*\+\s*([\d.,]+)/i);
    if (!m) return box.remove();
    const n = (s) => parseFloat(s.replace(/\./g, "").replace(",", "."));
    const [a, b] = [n(m[1]), n(m[2])];
    const out = box.querySelector("[data-resultado]");
    box.querySelector("input").addEventListener("input", (e) => {
      const x = parseFloat(e.target.value);
      out.textContent = isNaN(x) ? "—" : "R$ " + (a * x + b).toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    });
  });

  // ---------- expandir subcomposição dentro da tabela
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-expand]");
    if (!b) return;
    const tr = b.closest("tr");
    const aberto = b.getAttribute("aria-expanded") === "true";
    if (aberto) {
      tr.nextElementSibling?.classList.contains("sub-linha") && tr.nextElementSibling.remove();
      b.setAttribute("aria-expanded", "false");
      return;
    }
    b.setAttribute("aria-expanded", "true");
    const sub = document.createElement("tr");
    sub.className = "sub-linha";
    sub.innerHTML = `<td colspan="6"><small>Carregando…</small></td>`;
    tr.after(sub);
    const r = await fetch(b.dataset.expand);
    sub.firstElementChild.innerHTML = r.ok ? await r.text() : "<small>Erro ao carregar</small>";
  });
})();

// ---------- tema: automático -> claro -> escuro
(() => {
  const btn = document.getElementById("tema");
  if (!btn) return;
  const ordem = ["auto", "claro", "escuro"], rot = { auto: "Auto", claro: "Claro", escuro: "Escuro" };
  const ler = () => { try { return localStorage.getItem("tema") || "auto"; } catch (e) { return "auto"; } };
  const aplicar = (t) => {
    if (t === "auto") delete document.documentElement.dataset.tema; else document.documentElement.dataset.tema = t;
    document.getElementById("tema-txt").textContent = rot[t];
    btn.title = "Tema: " + rot[t].toLowerCase();
  };
  aplicar(ler());
  btn.addEventListener("click", () => {
    const t = ordem[(ordem.indexOf(ler()) + 1) % 3];
    try { localStorage.setItem("tema", t); } catch (e) {}
    aplicar(t);
  });
})();

// ---------- lista de orçamentos: filtro por texto
(() => {
  const campo = document.getElementById("orc-filtro");
  if (!campo) return;
  const cartoes = [...document.querySelectorAll(".orc")];
  campo.addEventListener("input", () => {
    const q = campo.value.trim().toLowerCase();
    let vis = 0;
    for (const c of cartoes) { const ok = !q || c.dataset.busca.includes(q); c.hidden = !ok; vis += ok; }
    const v = document.getElementById("orc-vazio");
    if (v) v.hidden = vis > 0;
  });
})();

// ---------- orçamento ativo (barra "Adicionando em")
(() => {
  const sel = document.getElementById("ativo-sel");
  if (!sel) return;
  let atual = sel.value;
  sel.addEventListener("change", async () => {
    if (sel.value === "novo") {
      const nome = prompt("Nome do novo orçamento:");
      if (!nome) { sel.value = atual; return; }
      const f = document.createElement("form");
      f.method = "post"; f.action = B + "/cesta/nova";
      f.innerHTML = '<input name="nome">'; f.elements.nome.value = nome;
      document.body.append(f); f.submit();
      return;
    }
    try {
      const r = await fetch(`${B}/cesta/${sel.value}/ativar`, { method: "POST" }).then((x) => x.json());
      atual = sel.value;
      document.getElementById("cesta-n").textContent = r.n;
      const nm = document.getElementById("cesta-nome");
      if (nm) nm.textContent = r.nome.length > 24 ? r.nome.slice(0, 23) + "…" : r.nome;
      toast(`Orçamento ativo: “${r.nome}”`);
    } catch { sel.value = atual; toast("Erro ao trocar o orçamento"); }
  });
})();

// ---------- editor de composição própria
(() => {
  const box = document.getElementById("propria");
  if (!box) return;
  const post = (url, dados = {}) => fetch(url, { method: "POST", body: new URLSearchParams(dados) })
    .then(async (r) => { if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.status); return r.json(); });
  const num = (s) => { s = String(s || "").trim(); if (s.includes(",")) s = s.replace(/\./g, "").replace(",", "."); const v = parseFloat(s); return isNaN(v) ? null : v; };
  const brl = (v) => v.toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const recalcular = () => {
    let soma = 0;
    box.querySelectorAll("tr[data-item]").forEach((tr) => {
      const p = num(tr.dataset.preco.replace(".", ",")), c = num(tr.querySelector("[data-coef]").value);
      const td = tr.querySelector("[data-total]");
      if (p === null || c === null) { td.textContent = "—"; return; }
      const t = Math.round((c * p + 1e-9) * 100) / 100; soma += t; td.textContent = "R$ " + brl(t);
    });
    const s = box.querySelector("[data-soma]"); if (s) s.textContent = "R$ " + brl(soma);
  };
  recalcular();
  box.addEventListener("input", (e) => { if (e.target.matches("[data-coef]")) recalcular(); });
  box.addEventListener("change", async (e) => {
    const i = e.target;
    try {
      if (i.matches("[data-coef]")) { await post(i.dataset.coef, { coeficiente: i.value }); toast("Salvo"); }
      else if (i.matches("[data-salvar]")) { await post(i.dataset.salvar, { [i.name]: i.value }); toast("Salvo"); }
    } catch { toast("Erro ao salvar"); }
  });
  box.addEventListener("click", async (e) => {
    const rm = e.target.closest("[data-remover]");
    if (rm) { await post(rm.dataset.remover); rm.closest("tr").remove(); recalcular(); toast("Removido"); return; }
    const add = e.target.closest("[data-propria-add]");
    if (add) {
      const [base, codigo] = add.dataset.propriaAdd.split(":");
      const coef = prompt(`Coeficiente de ${base} ${codigo} (por ${box.querySelector('[name=unidade]').value}):`, "1");
      if (coef === null) return;
      try { await post(`${B}/propria/${box.dataset.id}/item`, { base, codigo, coeficiente: coef }); location.reload(); }
      catch (err) { toast("Erro: " + err.message); }
    }
  });
  // busca embutida (mesma busca do site, botões "+" incluem na composição)
  const q = document.getElementById("propria-q"), res = document.getElementById("propria-res");
  let timer, ctrl;
  q.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      ctrl?.abort(); ctrl = new AbortController();
      const p = new URLSearchParams({ q: q.value.trim(), modo: "propria" });
      if (!q.value.trim()) { res.innerHTML = ""; return; }
      try { res.innerHTML = await (await fetch(B + "/buscar?" + p, { signal: ctrl.signal })).text(); } catch {}
    }, 250);
  });
})();
