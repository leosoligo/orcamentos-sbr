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
    t.textContent = msg; t.classList.remove("acoes"); t.classList.add("on");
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
        await window.seletor.adicionar(tipo, item_id);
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

// ---------- seletor do orçamento ativo (cabeçalho)
(() => {
  const raiz = document.getElementById("seletor");
  if (!raiz) return;
  const btn = document.getElementById("seletor-btn"), painel = document.getElementById("seletor-painel");
  const q = document.getElementById("seletor-q"), lista = document.getElementById("seletor-lista");
  const aviso = document.getElementById("seletor-aviso"), form = document.getElementById("seletor-novo");
  const brl = (v) => "R$ " + (v || 0).toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const enviar = async (url, dados = {}) => {
    const r = await fetch(url, { method: "POST", body: new URLSearchParams(dados) });
    const corpo = await r.json().catch(() => ({}));
    if (!r.ok && r.status !== 409) throw new Error(corpo.detail || r.status);
    return Object.assign(corpo, { _status: r.status });
  };
  let dados = { ativo_id: btn.dataset.id ? +btn.dataset.id : null, lista: [] }, pendente = null;

  // cabeçalho
  const mostrar = (r) => {
    dados.ativo_id = r.id;
    btn.dataset.id = r.id; btn.dataset.nome = r.nome;
    btn.classList.remove("vazio");
    btn.querySelector("small").textContent = "Adicionando em";
    document.getElementById("cesta-nome").textContent = r.nome;
    const n = document.getElementById("cesta-n"); n.hidden = false; n.textContent = r.n;
    document.getElementById("cesta-total").textContent = brl(r.total);
    btn.classList.remove("pulso"); void btn.offsetWidth; btn.classList.add("pulso");
  };

  // painel
  const desenhar = () => {
    const t = q.value.trim().toLowerCase();
    const itens = dados.lista.filter((o) => !t || `${o.nome} ${o.os || ""}`.toLowerCase().includes(t));
    lista.innerHTML = itens.map((o) => `
      <li><button type="button" data-escolher="${o.id}" class="${o.id === dados.ativo_id ? "atual" : ""}" aria-current="${o.id === dados.ativo_id}">
        <span class="ok" aria-hidden="true">${o.id === dados.ativo_id ? "✓" : ""}</span>
        <span class="nome">${esc(o.nome)}<small>${o.os ? "OS " + esc(o.os) + " · " : ""}${o.n} ${o.n === 1 ? "item" : "itens"} · ${esc(o.status || "")}</small></span>
        <span class="tot">${brl(o.total)}</span>
      </button></li>`).join("") || `<li class="seletor-vazio">${dados.lista.length ? "Nenhum orçamento encontrado." : "Nenhum orçamento ainda. Crie o primeiro abaixo."}</li>`;
  };
  const abrir = async (comAviso = false) => {
    aviso.hidden = !comAviso;
    painel.hidden = false; btn.setAttribute("aria-expanded", "true");
    try { dados = await (await fetch(B + "/cesta/resumo")).json(); } catch { /* mantém a lista anterior */ }
    desenhar();
    if (!dados.lista.length) { form.hidden = false; form.elements.nome.focus(); } else q.focus();
  };
  const fechar = () => { painel.hidden = true; btn.setAttribute("aria-expanded", "false"); form.hidden = true; q.value = ""; pendente = null; };
  btn.addEventListener("click", () => (painel.hidden ? abrir() : fechar()));
  document.addEventListener("click", (e) => { if (!painel.hidden && !raiz.contains(e.target) && !e.target.closest("[data-cesta], #toast")) fechar(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !painel.hidden) { fechar(); btn.focus(); } });
  q.addEventListener("input", desenhar);
  q.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); lista.querySelector("[data-escolher]")?.click(); } });

  const usar = async (r) => {
    mostrar(r);
    const p = pendente; fechar();
    if (p) await adicionar(p.tipo, p.item_id, r.id); else toast(`Agora adicionando em “${r.nome}”`);
  };
  lista.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-escolher]");
    if (!b) return;
    try { await usar(await enviar(`${B}/cesta/${b.dataset.escolher}/ativar`)); } catch { toast("Erro ao trocar o orçamento"); }
  });
  document.getElementById("seletor-mostrar-novo").addEventListener("click", () => { form.hidden = false; form.elements.nome.focus(); });
  form.querySelector("[data-cancelar]").addEventListener("click", () => { form.hidden = true; });
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    try { await usar(await enviar(B + "/cesta/nova", { nome: form.elements.nome.value, os: form.elements.os.value, json: 1 })); form.reset(); }
    catch { toast("Erro ao criar o orçamento"); }
  });

  // adicionar (botão + da pesquisa) com confirmação, Desfazer e Ver orçamento
  const avisar = (r) => {
    const t = document.getElementById("toast");
    t.innerHTML = `<span>Adicionado a “${esc(r.nome)}”</span><button type="button" data-desfazer="${r.item_id}">Desfazer</button><a href="${B}/orcamento?id=${r.id}">Ver orçamento</a>`;
    t.classList.add("on", "acoes");
    clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.remove("on", "acoes"), 5000);
  };
  document.getElementById("toast").addEventListener("click", async (e) => {
    const d = e.target.closest("[data-desfazer]"), t = e.currentTarget;
    if (!d) return;
    t.classList.remove("acoes");
    await enviar(`${B}/cesta/item/${d.dataset.desfazer}/remover`);
    const r = await (await fetch(B + "/cesta/resumo")).json();
    const o = r.lista.find((x) => x.id === r.ativo_id);
    if (o) mostrar(o);
    toast("Item removido");
  });
  const adicionar = async (tipo, item_id, cesta_id) => {
    const dadosAdd = { tipo, item_id };
    if (cesta_id) dadosAdd.cesta_id = cesta_id;
    const r = await enviar(B + "/cesta/adicionar", dadosAdd);
    if (r._status === 409) { await abrir(true); pendente = { tipo, item_id }; return; }
    mostrar(r); avisar(r);
  };
  window.seletor = { adicionar, abrir };

  // dica do botão + diz para onde vai o item
  document.addEventListener("mouseover", (e) => {
    const b = e.target.closest("[data-cesta]");
    if (b) b.title = btn.dataset.nome ? `Adicionar a “${btn.dataset.nome}”` : "Adicionar a um orçamento (escolher)";
  });

  // lista de orçamentos: "Usar para adicionar"
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-usar]");
    if (!b) return;
    try { const r = await enviar(`${B}/cesta/${b.dataset.usar}/ativar`); mostrar(r); location.reload(); } catch { toast("Erro"); }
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
