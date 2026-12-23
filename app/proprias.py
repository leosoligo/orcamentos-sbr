"""Composições próprias: montadas pelo usuário com insumos/composições SINAPI e SETOP e coeficientes.

O custo é calculado na referência do contexto (padrão, ou a data-base do orçamento). Ao entrar num
orçamento, o preço e a analítica são congelados no item (cesta_item.preco / cesta_item.extra).
Compartilhado pelo site (app/usuario.py) e pelo servidor MCP.
"""
import json
import unicodedata

from app import refs as referencias
from app.web import fmt_ref

BASE = "PROPRIA"
DDL = """
CREATE TABLE IF NOT EXISTS comp_propria (
    id            INTEGER PRIMARY KEY,
    codigo        TEXT NOT NULL UNIQUE,              -- PROP-001
    descricao     TEXT NOT NULL,
    unidade       TEXT NOT NULL DEFAULT 'UN',
    obs           TEXT NOT NULL DEFAULT '',
    criado_em     TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    atualizado_em TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS comp_propria_item (
    id          INTEGER PRIMARY KEY,
    comp_id     INTEGER NOT NULL REFERENCES comp_propria(id) ON DELETE CASCADE,
    ordem       INTEGER NOT NULL,
    base        TEXT NOT NULL,                       -- SINAPI | SETOP
    tipo        TEXT NOT NULL,                       -- C | I
    codigo      TEXT NOT NULL,
    descricao   TEXT,
    unidade     TEXT,
    coeficiente REAL NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_comp_propria_item ON comp_propria_item(comp_id, ordem);
"""


def _sem_acento(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c)).lower()


def _tocar(con, comp_id):
    con.execute("UPDATE comp_propria SET atualizado_em=datetime('now','localtime') WHERE id=?", (comp_id,))


def proximo_codigo(con):
    n = con.execute("SELECT coalesce(max(CAST(substr(codigo, 6) AS INTEGER)), 0) FROM comp_propria").fetchone()[0]
    return f"PROP-{n + 1:03d}"


def obter(con, comp_id=None, codigo=None):
    if codigo is not None:
        return con.execute("SELECT * FROM comp_propria WHERE codigo=?", (codigo.strip().upper(),)).fetchone()
    return con.execute("SELECT * FROM comp_propria WHERE id=?", (comp_id,)).fetchone()


def precificar(con, linhas, ctx):
    """Preço dos itens (base, codigo, coeficiente) no contexto. Insumo SINAPI sem preço no estado usa o de São Paulo,
    como faz o próprio SINAPI, e fica sinalizado (preco_sp). Retorna (itens, custo, faltando, textos das referências)."""
    from app import orcamento  # evita import circular
    itens, custo, faltando, refs = [], 0.0, 0, set()
    sp = referencias.ref_sp(con, ctx["SINAPI"])
    for it in linhas:
        it = dict(it)
        tipo, row = orcamento.localizar(con, it["base"], it["codigo"], ctx, it.get("tipo"))
        existe, preco_sp = bool(row), False
        if row and row["preco_ref"] is None and tipo == "I" and it["base"] == "SINAPI" and sp:
            _, do_sp = orcamento.localizar(con, "SINAPI", it["codigo"], {"SINAPI": sp}, "I")
            if do_sp["preco_ref"] is not None:
                row, preco_sp = do_sp, True
        preco = row["preco_ref"] if row else None
        total = it["coeficiente"] * preco if preco is not None else None  # sem arredondar: só o custo final é arredondado
        if total is None:
            faltando += 1
        else:
            custo += total
            refs.add(fmt_ref(row))
        itens.append(dict(it, tipo=tipo or it.get("tipo"), preco=preco, total=total, existe=existe, preco_sp=preco_sp,
                          referencia=fmt_ref(row) if row else None))
    return itens, round(custo + 1e-9, 2), faltando, sorted(refs)


def resumo(con, comp_id, ctx=None):
    """Composição com itens precificados no contexto (ou no padrão).
    Retorna dict(comp, itens, custo, faltando, refs) ou None."""
    comp = obter(con, comp_id)
    if not comp:
        return None
    linhas = con.execute("SELECT * FROM comp_propria_item WHERE comp_id=? ORDER BY ordem, id", (comp_id,)).fetchall()
    itens, custo, faltando, refs = precificar(con, linhas, ctx or referencias.contexto(con))
    return dict(comp=dict(comp), itens=itens, custo=custo, faltando=faltando, refs=refs)


def listar(con):
    saida = []
    for c in con.execute("SELECT id FROM comp_propria ORDER BY codigo").fetchall():
        r = resumo(con, c["id"])
        saida.append(dict(r["comp"], custo=r["custo"], n=len(r["itens"]), faltando=r["faltando"]))
    return saida


def buscar(con, q, limite=20, ctx=None):
    """Próprias cujo código/descrição contém todas as palavras de q (sem acento, qualquer ordem)."""
    palavras = _sem_acento(q).split()
    if not palavras:
        return []
    achadas = []
    for c in con.execute("SELECT id, codigo, descricao FROM comp_propria ORDER BY codigo").fetchall():
        alvo = _sem_acento(f"{c['codigo']} {c['descricao']}")
        if all(p in alvo for p in palavras):
            achadas.append(c["id"])
    out = []
    for cid in achadas[:limite]:
        r = resumo(con, cid, ctx)
        out.append(dict(r["comp"], custo=r["custo"], faltando=r["faltando"]))
    return out


def adicionar_item(con, comp_id, base, codigo, coeficiente=1.0, ctx=None):
    """Inclui insumo/composição SINAPI ou SETOP. Retorna (item_id, None) ou (None, erro)."""
    from app import orcamento
    base = (base or "").strip().upper()
    if base not in ("SINAPI", "SETOP"):
        return None, f"{base} {codigo}: só itens SINAPI ou SETOP podem compor uma composição própria"
    ctx = ctx or referencias.contexto(con)
    tipo, row = orcamento.localizar(con, base, codigo, ctx)
    if not tipo:
        return None, f"{base} {codigo}: não existe em {fmt_ref(ctx[base]) if ctx[base] else base}"
    ordem = con.execute("SELECT coalesce(max(ordem),0)+1 FROM comp_propria_item WHERE comp_id=?", (comp_id,)).fetchone()[0]
    cur = con.execute(
        """INSERT INTO comp_propria_item (comp_id, ordem, base, tipo, codigo, descricao, unidade, coeficiente)
           VALUES (?,?,?,?,?,?,?,?)""",
        (comp_id, ordem, base, tipo, row["codigo"], row["descricao"], row["unidade"], float(coeficiente)))
    _tocar(con, comp_id)
    return cur.lastrowid, None


def criar(con, descricao, unidade="UN", obs="", itens=(), ctx=None):
    """itens: [(base, codigo, coeficiente), ...]. Retorna (id, codigo, erros)."""
    codigo = proximo_codigo(con)
    cur = con.execute("INSERT INTO comp_propria (codigo, descricao, unidade, obs) VALUES (?,?,?,?)",
                      (codigo, descricao.strip().upper(), (unidade or "UN").strip().upper(), (obs or "").strip()))
    erros = []
    for base, cod, coef in itens:
        _, erro = adicionar_item(con, cur.lastrowid, base, cod, coef, ctx)
        if erro:
            erros.append(erro)
    return cur.lastrowid, codigo, erros


def editar(con, comp_id, descricao=None, unidade=None, obs=None):
    if descricao is not None and descricao.strip():
        con.execute("UPDATE comp_propria SET descricao=? WHERE id=?", (descricao.strip().upper(), comp_id))
    if unidade is not None and unidade.strip():
        con.execute("UPDATE comp_propria SET unidade=? WHERE id=?", (unidade.strip().upper(), comp_id))
    if obs is not None:
        con.execute("UPDATE comp_propria SET obs=? WHERE id=?", (obs.strip(), comp_id))
    _tocar(con, comp_id)


def substituir_itens(con, comp_id, itens, ctx=None):
    con.execute("DELETE FROM comp_propria_item WHERE comp_id=?", (comp_id,))
    erros = []
    for base, cod, coef in itens:
        _, erro = adicionar_item(con, comp_id, base, cod, coef, ctx)
        if erro:
            erros.append(erro)
    _tocar(con, comp_id)
    return erros


def duplicar(con, comp_id):
    c = obter(con, comp_id)
    novo, codigo, _ = criar(con, f"{c['descricao']} (CÓPIA)", c["unidade"], c["obs"])
    con.execute("""INSERT INTO comp_propria_item (comp_id, ordem, base, tipo, codigo, descricao, unidade, coeficiente)
                   SELECT ?, ordem, base, tipo, codigo, descricao, unidade, coeficiente
                   FROM comp_propria_item WHERE comp_id=?""", (novo, comp_id))
    return novo


def para_orcamento(con, codigo, ctx):
    """Linha no formato de orcamento.localizar, com preço e analítica congelados para o orçamento."""
    c = obter(con, codigo=codigo)
    if not c:
        return None
    r = resumo(con, c["id"], ctx)
    extra = dict(propria=True, custo=r["custo"], refs=r["refs"], arredonda="total", itens=[
        dict(base=i["base"], tipo=i["tipo"], codigo=i["codigo"], descricao=i["descricao"], unidade=i["unidade"],
             coeficiente=i["coeficiente"], preco=i["preco"], total=i["total"]) for i in r["itens"]])
    return dict(base=BASE, codigo=c["codigo"], descricao=c["descricao"], unidade=c["unidade"],
                preco_ref=r["custo"] if r["itens"] and not r["faltando"] else None,
                referencia="Própria · " + ("; ".join(r["refs"]) or "sem itens"),
                extra=json.dumps(extra, ensure_ascii=False), faltando=r["faltando"], n_itens=len(r["itens"]))


_POR_HORA = {"equipamento", "maodeobra"}  # grupos SETOP com valores por hora (÷ produção da equipe)


def _grupo(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if c.isalnum()).lower()


def _br(v, casas=2):
    return f"{v:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def coeficientes(base, c, itens):
    """Coeficientes por unidade da composição oficial `c`. SETOP: equipamento e mão de obra são por hora (÷ produção da equipe),
    com a hora improdutiva do equipamento e o FIC/FIT embutidos, para o custo bater com o oficial.
    Retorna (coeficientes, por_hora); coeficientes=None quando a produção é variável."""
    ex = json.loads(c["extra"]) if c["extra"] else {}
    por_hora = base == "SETOP" and any(_grupo(i["grupo"]) in _POR_HORA for i in itens)
    if por_hora and not c["producao"]:
        if ex.get("producao_formula"):
            return None, True
        por_hora = False  # sem produção informada: os coeficientes já são por unidade
    fator_hora = (1 + (ex.get("fic") or 0) + (ex.get("fit") or 0)) / c["producao"] if por_hora else 1.0
    coefs = []
    for i in itens:
        coef = i["coeficiente"] or 0.0
        if por_hora and _grupo(i["grupo"]) in _POR_HORA:
            ie = json.loads(i["extra"]) if i["extra"] else {}
            if ie.get("ut_prod") is not None and i["preco_unit"]:
                coef *= ie["ut_prod"] + (ie.get("ut_improd") or 0) * (ie.get("vl_hr_improd") or 0) / i["preco_unit"]
            coef = coef * fator_hora if c["custo_horario"] else 0.0
        coefs.append(coef)
    return coefs, por_hora


def copiar_oficial(con, composicao_id):
    """Cria uma composição própria editável com os itens e coeficientes de uma composição SINAPI/SETOP.

    SETOP: coeficientes de equipamento e mão de obra viram "por unidade" (÷ produção da equipe), com a hora
    improdutiva do equipamento e o FIC/FIT embutidos no coeficiente, para o custo bater com o oficial.
    Retorna (id, None) ou (None, erro)."""
    c = con.execute("""SELECT c.*, r.base, r.uf, r.regiao, r.mes_ano, r.desonerado, r.catalogo_id
                       FROM composicao c JOIN referencia r ON r.id=c.ref_id WHERE c.id=?""", (composicao_id,)).fetchone()
    if not c:
        return None, "Composição não encontrada"
    ex = json.loads(c["extra"]) if c["extra"] else {}
    itens = con.execute("""SELECT * FROM comp_item WHERE composicao_id=(SELECT id FROM composicao WHERE ref_id=? AND codigo=?)
                           ORDER BY ordem""", (c["catalogo_id"], c["codigo"])).fetchall()
    coefs, por_hora = coeficientes(c["base"], c, itens)
    if coefs is None:
        return None, (f"{c['codigo']}: a produção da equipe é variável ({ex['producao_formula']}); "
                      "crie a composição própria manualmente com os coeficientes desejados")
    notas = [f"Baseada em {c['base']} {c['codigo']} ({fmt_ref(c)})"
             + (f", custo oficial R$ {_br(c['custo'])}" if c["custo"] is not None else "") + "."]
    if por_hora:
        fic = (ex.get("fic") or 0) + (ex.get("fit") or 0)
        notas.append(f"Equipamento e mão de obra: coeficiente por hora ÷ produção da equipe ({_br(c['producao'], 4)} "
                     f"{c['unidade']}/h)" + (f", com FIC/FIT de {_br(fic * 100, 3)}%" if fic else "")
                     + "; hora improdutiva do equipamento embutida no coeficiente.")
        if not c["custo_horario"]:
            notas.append("Na SETOP o custo horário desta composição é zero: equipamento e mão de obra entram com coeficiente 0.")
    codigo = proximo_codigo(con)
    cur = con.execute("INSERT INTO comp_propria (codigo, descricao, unidade, obs) VALUES (?,?,?,?)",
                      (codigo, c["descricao"], c["unidade"], " ".join(notas)))
    novo = cur.lastrowid
    for k, (i, coef) in enumerate(zip(itens, coefs), 1):
        con.execute("""INSERT INTO comp_propria_item (comp_id, ordem, base, tipo, codigo, descricao, unidade, coeficiente)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (novo, k, c["base"], "C" if i["tipo_item"] == "COMPOSICAO" else "I", i["codigo"], i["descricao"],
                     i["unidade"], round(coef, 8)))
    return novo, None
