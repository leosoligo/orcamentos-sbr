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
  const toast = (msg, ms = 1600) => {
    const t = document.getElementById("toast");
    t.textContent = msg; t.classList.remove("acoes"); t.classList.add("on");
    clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.remove("on"), ms);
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
    if (!r.ok) {
      const txt = await r.text();
      let msg = ""; try { msg = JSON.parse(txt).detail; } catch { /* resposta sem JSON */ }
      throw Object.assign(new Error(txt), { aviso: r.status === 422 && typeof msg === "string" ? msg : "" });
    }
    return r.headers.get("content-type")?.includes("json") ? r.json() : r.text();
  };
  const lerNum = (s) => {
    s = String(s ?? "").trim();
    if (!s) return NaN;
    if (s.includes(",")) s = s.replace(/\./g, "").replace(",", ".");
    return parseFloat(s);
  };
  const brl = (v) => v.toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

  // ---------- favoritar
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-favorito]");
    if (!b) return;
    e.preventDefault();
    const [tipo, item_id] = b.dataset.favorito.split(":");
    try {
      const r = await post(B + "/favorito", { tipo, item_id });
      b.setAttribute("aria-pressed", r.favorito);
      toast(r.favorito ? "Adicionado aos favoritos" : "Removido dos favoritos");
    } catch { toast("Erro — tente novamente"); }
  });

  // ---------- expandir os itens de uma composição (dentro da tabela ou de um resultado da busca)
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-expand]");
    if (!b) return;
    const linha = b.closest("tr, li"), prox = linha.nextElementSibling;
    if (b.getAttribute("aria-expanded") === "true") {
      if (prox?.classList.contains("sub-linha")) prox.remove();
      b.setAttribute("aria-expanded", "false");
      return;
    }
    b.setAttribute("aria-expanded", "true");
    const sub = document.createElement(linha.tagName);
    sub.className = "sub-linha";
    sub.innerHTML = linha.tagName === "TR" ? `<td colspan="${linha.cells.length}"><small>Carregando…</small></td>` : "<div><small>Carregando…</small></div>";
    linha.after(sub);
    const r = await fetch(b.dataset.expand).catch(() => null);
    sub.firstElementChild.innerHTML = r?.ok ? await r.text() : "<small>Erro ao carregar</small>";
  });

  // ---------- calculadora de custo em função da distância (SETOP transporte: "aX + b")
  document.querySelectorAll("[data-formula]").forEach((box) => {
    const m = box.dataset.formula.match(/([\d.,]+)\s*X(?:\s*\+\s*([\d.,]+))?/i);
    if (!m) return box.remove();
    const n = (s) => parseFloat(s.replace(/\./g, "").replace(",", "."));
    const [a, b] = [n(m[1]), m[2] ? n(m[2]) : 0];
    const out = box.querySelector("[data-resultado]");
    box.querySelector("input").addEventListener("input", (e) => {
      const x = parseFloat(e.target.value);
      out.textContent = isNaN(x) ? "—" : "R$ " + brl(a * x + b);
    });
  });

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

  // ---------- menus suspensos e confirmações
  document.addEventListener("click", (e) => {
    const aberto = e.target.closest("details.pop");
    document.querySelectorAll("details.pop[open]").forEach((d) => {
      if (d !== aberto || e.target.closest(".pop-lista a, .pop-lista button")) d.open = false;
    });
  });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    document.querySelectorAll("details.pop[open]").forEach((d) => { d.open = false; d.querySelector("summary").focus(); });
  });
  document.addEventListener("submit", (e) => {
    const msg = e.target.dataset?.confirmar;
    if (msg && !confirm(msg)) e.preventDefault();
  });

  // ---------- categorias dos orçamentos
  const novaCategoria = async () => {
    const nome = prompt("Nome da categoria (ex.: SMEC):");
    if (!nome || !nome.trim()) return null;
    try { return await post(B + "/categoria/nova", { nome }); } catch (err) { toast(err.aviso || "Erro ao criar a categoria", 5000); return null; }
  };
  document.querySelectorAll("select[data-categoria]").forEach((s) => { s.dataset.antes = s.value; });
  document.addEventListener("change", async (e) => {
    const s = e.target.closest("select[data-categoria]");
    if (!s) return;
    if (s.value === "nova") {
      const c = await novaCategoria();
      if (!c) { s.value = s.dataset.antes; return; }
      if (![...s.options].some((o) => o.value === String(c.id))) s.querySelector('[value="nova"]').before(new Option(c.nome, c.id));
      s.value = String(c.id);
    }
    if (s.dataset.catSalvar) {
      try { await post(s.dataset.catSalvar, { categoria: s.value }); toast("Categoria salva"); }
      catch { s.value = s.dataset.antes; toast("Erro ao salvar"); return; }
      if (s.closest(".cat")) location.reload();
    }
    s.dataset.antes = s.value;
  });
  document.getElementById("nova-categoria")?.addEventListener("click", async () => { if (await novaCategoria()) location.reload(); });
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-cat-renomear], [data-cat-excluir]");
    if (!b) return;
    try {
      if (b.dataset.catRenomear) {
        const nome = prompt("Novo nome da categoria:", b.dataset.nome);
        if (!nome || !nome.trim() || nome === b.dataset.nome) return;
        await post(`${B}/categoria/${b.dataset.catRenomear}/renomear`, { nome });
      } else {
        if (!confirm(`Excluir a categoria “${b.dataset.nome}”? Os orçamentos dela não são apagados: ficam em “Sem categoria”.`)) return;
        await post(`${B}/categoria/${b.dataset.catExcluir}/excluir`);
      }
      location.reload();
    } catch (err) { toast(err.aviso || "Erro — tente novamente", err.aviso ? 5000 : 1600); }
  });

  // ---------- página do orçamento (macroitens, numeração, busca embutida)
  const cesta = document.getElementById("cesta");
  if (cesta) {
    const cid = cesta.dataset.id;
    const recalcular = () => {
      const bdi = (lerNum(cesta.querySelector("[data-bdi]").value) || 0) / 100;
      let soma = 0, somaBdi = 0, titulo = null, sub = 0, nt = 0, ni = 0;
      const fecharGrupo = () => { if (titulo) titulo.querySelector("[data-subtotal]").textContent = "R$ " + brl(sub); };
      cesta.querySelectorAll("#cesta-tabela tr[data-item]").forEach((tr) => {
        if (tr.hasAttribute("data-titulo")) {
          fecharGrupo(); titulo = tr; sub = 0; nt += 1; ni = 0;
          tr.querySelector("[data-num]").textContent = nt;
          return;
        }
        ni += 1;
        tr.querySelector("[data-num]").textContent = titulo ? `${nt}.${ni}` : ni;
        const q = lerNum(tr.querySelector("[name=quantidade]").value) || 0;
        const p = lerNum(tr.querySelector("[name=preco]").value);
        const cel = tr.querySelector("[data-total]"), celBdi = tr.querySelector("[data-pbdi]");
        if (isNaN(p)) { cel.textContent = celBdi.textContent = "—"; return; }
        const r2 = (v) => Math.round((v + 1e-9) * 100) / 100;  // mesmo arredondamento do servidor/planilha
        const pBdi = r2(p * (1 + bdi));
        const tot = r2(q * pBdi);
        soma += r2(q * p);
        somaBdi += tot; sub += tot;
        celBdi.textContent = brl(pBdi);
        cel.textContent = brl(tot);
      });
      fecharGrupo();
      const por = (sel, txt) => { cesta.querySelector(sel).textContent = txt; };
      por("[data-soma]", "R$ " + brl(soma)); por("[data-soma-bdi]", "R$ " + brl(somaBdi));
      por("[data-valor-bdi]", "R$ " + brl(somaBdi - soma));
      cesta.querySelectorAll("#cesta-tabela tr[data-item]").forEach((tr) => {
        const v = lerNum(tr.querySelector("[data-subtotal], [data-total]").textContent.replace("R$", ""));
        tr.querySelector("[data-peso]").textContent = somaBdi && !isNaN(v) ? brl(v / somaBdi * 100) + "%" : "—";
      });
      por("[data-pct]", (bdi * 100).toLocaleString("pt-BR", { maximumFractionDigits: 2 }));
    };
    // macroitens recolhidos: lembrados por orçamento nesta sessão
    const chaveDobra = "recolhidos-" + cid;
    let dobrados = new Set(JSON.parse(sessionStorage.getItem(chaveDobra) || "[]"));
    const dobrar = () => {
      sessionStorage.setItem(chaveDobra, JSON.stringify([...dobrados]));
      cesta.querySelectorAll("tr[data-titulo]").forEach((t) => t.querySelector("[data-dobrar]").setAttribute("aria-expanded", !dobrados.has(t.dataset.item)));
      cesta.querySelectorAll("tr[data-grupo]").forEach((t) => { t.hidden = dobrados.has(t.dataset.grupo); });
    };
    // seleção de várias linhas
    const barraSel = document.getElementById("orc-selecao"), destino = document.getElementById("sel-destino");
    const marcados = () => [...cesta.querySelectorAll("[data-sel]:checked")];
    const contarSel = () => {
      const n = marcados().length;
      barraSel.hidden = !n;
      document.getElementById("sel-n").textContent = `${n} ${n === 1 ? "item selecionado" : "itens selecionados"}`;
      const marcar = (cx, itens) => { const m = itens.filter((i) => i.checked).length; cx.checked = m > 0 && m === itens.length; cx.indeterminate = m > 0 && m < itens.length; };
      const todos = cesta.querySelector("[data-sel-todos]");
      if (todos) marcar(todos, [...cesta.querySelectorAll("[data-sel]")]);
      cesta.querySelectorAll("[data-sel-grupo]").forEach((g) => marcar(g, [...cesta.querySelectorAll(`tr[data-grupo="${g.closest("tr").dataset.item}"] [data-sel]`)]));
    };
    // "Incluir em": opções vêm da tabela (macroitens atuais); a escolha fica guardada por orçamento
    const incluirEm = document.getElementById("incluir-em");
    const chave = "incluir-em-" + cid;
    const opcoes = () => {
      const atual = incluirEm.value || sessionStorage.getItem(chave) || "";
      incluirEm.innerHTML = document.getElementById("incluir-em-opcoes").innerHTML;
      incluirEm.value = [...incluirEm.options].some((o) => o.value === atual) ? atual : "";
    };
    const opcoesDestino = () => {
      destino.innerHTML = document.getElementById("incluir-em-opcoes").innerHTML;
      destino.options[0].textContent = "Início, fora de macroitem";
    };
    incluirEm.addEventListener("change", () => sessionStorage.setItem(chave, incluirEm.value));
    // recarrega só a tabela, sem perder a busca
    const atualizar = async (focar) => {
      const html = await (await fetch(`${B}/orcamento?id=${cid}`)).text();
      const novo = new DOMParser().parseFromString(html, "text/html").getElementById("cesta-tabela");
      document.getElementById("cesta-tabela").replaceWith(novo);
      opcoes(); opcoesDestino(); recalcular(); contarSel();
      if (focar) {
        const tr = cesta.querySelector(`tr[data-item="${focar}"]`);
        if (tr?.dataset.grupo) dobrados.delete(tr.dataset.grupo);
      }
      dobrar();
      if (focar) {
        const tr = cesta.querySelector(`tr[data-item="${focar}"]`);
        if (tr) {
          tr.classList.add("novo"); tr.scrollIntoView({ block: "center", behavior: "smooth" });
          const i = tr.querySelector("[name=quantidade], .macro-nome"); i?.focus(); i?.select();
        }
      }
    };
    cesta.addEventListener("input", (e) => { if (!e.target.closest(".incluir")) recalcular(); });
    cesta.addEventListener("change", async (e) => {
      const cx = e.target;
      if (cx.matches("[data-sel], [data-sel-todos], [data-sel-grupo]")) {
        const alvo = cx.matches("[data-sel-todos]") ? "[data-sel]" : cx.matches("[data-sel-grupo]") ? `tr[data-grupo="${cx.closest("tr").dataset.item}"] [data-sel]` : "";
        if (alvo) cesta.querySelectorAll(alvo).forEach((i) => { i.checked = cx.checked; });
        contarSel();
        return;
      }
      const i = e.target.closest("[data-salvar]");
      if (!i) return;
      try {
        await post(i.dataset.salvar, { [i.name]: i.value }); toast("Salvo");
        if (i.classList.contains("macro-nome")) await atualizar();
      } catch (err) { toast(err.aviso || "Erro ao salvar", err.aviso ? 5000 : 1600); }
    });
    cesta.addEventListener("click", async (e) => {
      const add = e.target.closest("[data-orc-add]");
      if (add) {
        const [tipo, item_id] = add.dataset.orcAdd.split(":");
        const dados = { tipo, item_id };
        if (incluirEm.value) dados.titulo_id = incluirEm.value;
        try {
          const r = await post(`${B}/cesta/${cid}/incluir`, dados);
          await atualizar(r.item_id);
          toast(r.sem_preco ? "Incluído sem preço (não há na data-base): informe o preço" : `Incluído em ${incluirEm.selectedOptions[0]?.textContent || "orçamento"}`, r.sem_preco ? 5000 : 1600);
        } catch (err) { toast(err.aviso || "Erro ao incluir", err.aviso ? 7000 : 1600); }
        return;
      }
      const db = e.target.closest("[data-dobrar]");
      if (db) {
        const id = db.closest("tr").dataset.item;
        dobrados.has(id) ? dobrados.delete(id) : dobrados.add(id);
        dobrar();
        return;
      }
      const b = e.target.closest("[data-mover], [data-remover]");
      if (!b) return;
      const tr = b.closest("tr");
      const id = tr.dataset.item;
      try {
        if (b.hasAttribute("data-remover")) {
          const dados = {};
          if (tr.hasAttribute("data-titulo")) {
            const temItens = cesta.querySelector(`tr[data-grupo="${id}"]`);
            if (temItens) {
              const r = prompt("Excluir macroitem:\n1 - só o título (os itens passam para o grupo anterior)\n2 - o grupo todo, com os itens", "1");
              if (r === null || !["1", "2"].includes(r.trim())) return;
              if (r.trim() === "2") dados.grupo = 1;
            }
          }
          await post(`${B}/cesta/item/${id}/remover`, dados);
        } else {
          await post(`${B}/cesta/item/${id}/mover`, { direcao: +b.dataset.mover });
        }
        await atualizar();
        if (b.dataset.mover) {  // reabre o menu da linha para mover mais de uma posição
          const m = cesta.querySelector(`tr[data-item="${id}"] details.pop`);
          if (m) { m.open = true; m.querySelector(`[data-mover="${b.dataset.mover}"]`).focus(); }
        }
      } catch (err) { toast(err.aviso || "Erro — tente novamente", err.aviso ? 5000 : 1600); }
    });
    document.getElementById("sel-limpar").addEventListener("click", () => { marcados().forEach((i) => { i.checked = false; }); contarSel(); });
    document.getElementById("sel-mover").addEventListener("click", async () => {
      try {
        const r = await post(`${B}/cesta/${cid}/itens/mover`, { ids: marcados().map((i) => i.value).join(","), titulo_id: destino.value });
        const nome = destino.selectedOptions[0].textContent;
        if (destino.value) dobrados.delete(destino.value);
        await atualizar();
        toast(`${r.n} ${r.n === 1 ? "item movido" : "itens movidos"} para ${nome}`, 3000);
      } catch { toast("Erro ao mover"); }
    });
    document.getElementById("sel-remover").addEventListener("click", async () => {
      const ids = marcados().map((i) => i.value);
      if (!confirm(`Remover ${ids.length === 1 ? "1 item" : ids.length + " itens"} do orçamento?`)) return;
      try { const r = await post(`${B}/cesta/${cid}/itens/remover`, { ids: ids.join(",") }); await atualizar(); toast(r.n === 1 ? "1 item removido" : `${r.n} itens removidos`); }
      catch { toast("Erro ao remover"); }
    });
    // coluna de peso (preferência deste aparelho) e Excel com vários relatórios
    const btPeso = document.querySelector('[data-acao="peso"]');
    const mostrarPeso = (sim) => {
      cesta.classList.toggle("com-peso", sim); btPeso.setAttribute("aria-pressed", sim);
      btPeso.textContent = sim ? "Ocultar coluna de peso" : "Mostrar coluna de peso";
      try { localStorage.setItem("coluna-peso", sim ? "1" : ""); } catch (e) {}
    };
    let peso = ""; try { peso = localStorage.getItem("coluna-peso"); } catch (e) {}
    mostrarPeso(!!peso);
    const dlg = document.getElementById("excel-rel");
    dlg.querySelector("[data-fechar]").addEventListener("click", () => dlg.close());
    dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close(); });
    dlg.querySelector("form").addEventListener("submit", (e) => {
      if (!dlg.querySelector('[name="partes"]:checked')) { e.preventDefault(); toast("Marque pelo menos um relatório", 3000); return; }
      setTimeout(() => dlg.close(), 0);
    });
    // barra de ações
    document.querySelector(".barra-orc").addEventListener("click", (e) => {
      const acao = e.target.closest("[data-acao]")?.dataset.acao;
      if (acao === "peso") mostrarPeso(!cesta.classList.contains("com-peso"));
      else if (acao === "excel") dlg.showModal();
      else if (acao === "recolher" || acao === "expandir") {
        dobrados = new Set(acao === "recolher" ? [...cesta.querySelectorAll("tr[data-titulo]")].map((t) => t.dataset.item) : []);
        dobrar();
      } else if (acao === "obs") {
        const d = document.getElementById("orc-obs"); d.open = !d.open; if (d.open) d.querySelector("textarea").focus();
      } else if (acao === "incluir") {
        document.getElementById("incluir").scrollIntoView({ behavior: "smooth", block: "start" }); q.focus({ preventScroll: true });
      } else if (acao === "macro") document.getElementById("novo-macro").click();
    });
    document.getElementById("novo-macro").addEventListener("click", async () => {
      const nome = prompt("Nome do macroitem (ex.: Pintura):");
      if (!nome || !nome.trim()) return;
      const r = await post(`${B}/cesta/${cid}/titulo`, { nome });
      await atualizar();
      incluirEm.value = String(r.id); sessionStorage.setItem(chave, incluirEm.value);
      toast("Macroitem criado — os próximos serviços entram nele");
    });
    // busca embutida
    const q = document.getElementById("incluir-q"), res = document.getElementById("incluir-res");
    let timer, ctrl;
    q.addEventListener("input", () => {
      clearTimeout(timer);
      timer = setTimeout(async () => {
        ctrl?.abort(); ctrl = new AbortController();
        if (!q.value.trim()) { res.innerHTML = ""; return; }
        const p = new URLSearchParams({ q: q.value.trim(), modo: "orcamento", cesta: cid });
        try { res.innerHTML = await (await fetch(B + "/buscar?" + p, { signal: ctrl.signal })).text(); } catch { /* cancelada */ }
      }, 250);
    });
    opcoes(); opcoesDestino();
    recalcular(); dobrar(); contarSel();
  }
})();

// ---------- importar itens de outro orçamento: marcar por grupo
(() => {
  const f = document.getElementById("imp-itens");
  if (!f) return;
  const itens = [...f.querySelectorAll('[name="itens"]')];
  const contar = () => {
    const n = itens.filter((i) => i.checked).length;
    document.getElementById("imp-n").textContent = n ? `${n} ${n === 1 ? "item marcado" : "itens marcados"}` : "Nenhum item marcado";
    const marcar = (cx, l) => { const m = l.filter((i) => i.checked).length; cx.checked = m > 0 && m === l.length; cx.indeterminate = m > 0 && m < l.length; };
    marcar(f.querySelector("[data-imp-todos]"), itens);
    f.querySelectorAll("[data-imp-grupo]").forEach((g) => marcar(g, itens.filter((i) => i.dataset.grupoDe === g.dataset.impGrupo)));
  };
  f.addEventListener("change", (e) => {
    const t = e.target, g = t.dataset.impGrupo;
    if (t.matches("[data-imp-todos]")) itens.forEach((i) => { i.checked = t.checked; });
    else if (g) itens.filter((i) => i.dataset.grupoDe === g).forEach((i) => { i.checked = t.checked; });
    contar();
  });
  f.addEventListener("submit", (e) => { if (!itens.some((i) => i.checked)) { e.preventDefault(); toast("Marque os itens que quer trazer", 3000); } });
  contar();
})();

// ---------- menu lateral: recolher (computador) e gaveta (celular)
(() => {
  const raiz = document.documentElement, lateral = document.getElementById("lateral");
  if (!lateral) return;
  const abrir = document.getElementById("abrir-menu"), fundo = document.getElementById("lateral-fundo");
  document.getElementById("recolher").addEventListener("click", () => {
    const r = raiz.dataset.menu === "recolhido";
    if (r) delete raiz.dataset.menu; else raiz.dataset.menu = "recolhido";
    try { localStorage.setItem("menu", r ? "aberto" : "recolhido"); } catch (e) {}
  });
  const gaveta = (aberta) => { lateral.classList.toggle("aberta", aberta); fundo.hidden = !aberta; abrir.setAttribute("aria-expanded", aberta); };
  abrir.addEventListener("click", () => { gaveta(true); lateral.querySelector(".modulos a").focus(); });
  fundo.addEventListener("click", () => gaveta(false));
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && lateral.classList.contains("aberta")) { gaveta(false); abrir.focus(); } });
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
    for (const s of document.querySelectorAll(".cat")) {
      const tem = s.querySelector(".orc:not([hidden])");
      s.hidden = q && !tem;
      if (q && tem) s.firstElementChild.open = true;
    }
  });
  // categorias recolhidas: lembradas neste aparelho
  const ler = () => { try { return new Set(JSON.parse(localStorage.getItem("cat-recolhidas") || "[]")); } catch (e) { return new Set(); } };
  document.querySelectorAll(".cat").forEach((s) => {
    const d = s.firstElementChild;
    if (ler().has(s.dataset.cat)) d.open = false;
    d.querySelector("summary").addEventListener("click", () => {
      const r = ler(); d.open ? r.add(s.dataset.cat) : r.delete(s.dataset.cat);  // antes de alternar
      try { localStorage.setItem("cat-recolhidas", JSON.stringify([...r])); } catch (e) {}
    });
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
      const t = c * p; soma += t;
      td.textContent = "R$ " + t.toLocaleString("pt-BR", { minimumFractionDigits: 4, maximumFractionDigits: 4 });
    });
    const s = box.querySelector("[data-soma]"); if (s) s.textContent = "R$ " + brl(Math.round((soma + 1e-9) * 100) / 100);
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
      try { await post(`${B}/propria/${box.dataset.id}/item`, { base, codigo, coeficiente: coef, ref: box.dataset.ref || "" }); location.reload(); }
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
      const p = new URLSearchParams({ q: q.value.trim(), modo: "propria", ref: box.dataset.ref || "" });
      if (!q.value.trim()) { res.innerHTML = ""; return; }
      try { res.innerHTML = await (await fetch(B + "/buscar?" + p, { signal: ctrl.signal })).text(); } catch {}
    }, 250);
  });
})();

// ---------- seletor de referência SINAPI (mês + estado e, no orçamento, encargos), ver _ref.html
(() => {
  // na captura: o campo oculto já está certo quando o formulário reage à mudança
  document.addEventListener("change", (e) => {
    const s = e.target.closest?.("[data-ref-sel]");
    if (!s) return;
    const mes = s.querySelector("[data-mes]"), uf = s.querySelector("[data-uf]"), campo = s.querySelector("[data-ref]");
    const enc = s.querySelector("[data-encargos]");
    const ufs = Object.fromEntries(mes.selectedOptions[0].dataset.ufs.split(",").map((x) => x.split(":")));
    if (e.target === mes) {
      const antes = s.dataset.escolhido || uf.value;
      s.dataset.escolhido = antes;  // lembra o estado ao passar por um mês que só tem outro
      uf.innerHTML = Object.keys(ufs).map((u) => `<option>${u}</option>`).join("");
      uf.value = ufs[antes] ? antes : ufs.MG ? "MG" : Object.keys(ufs)[0];
    } else if (e.target === uf) s.dataset.escolhido = uf.value;
    const regimes = ufs[uf.value];
    let des = regimes[0];
    if (enc) {
      if (e.target === enc) s.dataset.encargos = enc.value;
      const antes = s.dataset.encargos || enc.value;
      if (enc.value) s.dataset.encargos = antes;
      des = antes && regimes.includes(antes) ? antes : regimes[0];
      enc.innerHTML = [...regimes].map((d) => `<option value="${d}">${d === "1" ? "Desonerado" : "Não desonerado"}</option>`).join("");
      enc.value = des;
    }
    const chave = `SINAPI:${uf.value}:${mes.value}:${des}`;
    campo.value = chave === s.dataset.padrao ? "" : chave;
    const f = s.closest("form[data-auto]");
    if (f) f.submit();
  }, true);
  // encargos no cabeçalho do orçamento: vazio troca direto; com itens, passa pela comparação (os preços são congelados)
  const sel = document.querySelector("[data-encargos-orc]");
  if (sel) sel.addEventListener("change", () => {
    const f = sel.form, chave = sel.value;
    sel.value = sel.dataset.atual;  // ao voltar da comparação, mostra o que está valendo
    if (!document.querySelector("#cesta-tabela tr[data-item]:not([data-titulo])")) { f.elements.ref.value = chave; f.submit(); }
    else location.href = `${sel.dataset.comparar}&ref=${encodeURIComponent(chave)}`;
  });
})();
