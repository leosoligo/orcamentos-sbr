"""Composições próprias: montadas pelo usuário com insumos/composições SINAPI e SETOP e coeficientes.

O custo é sempre calculado com a referência mais recente de cada item (base + código). Ao entrar num
orçamento, o preço e a analítica são congelados no item (cesta_item.preco / cesta_item.extra).
Compartilhado pelo site (app/usuario.py) e pelo servidor MCP.
"""
import json
import unicodedata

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


def resumo(con, comp_id):
    """Composição com itens precificados pela referência mais recente.
    Retorna dict(comp, itens, custo, faltando, refs) ou None."""
    from app import orcamento  # evita import circular
    comp = obter(con, comp_id)
    if not comp:
        return None
    itens, custo, faltando, refs = [], 0.0, 0, set()
    for it in con.execute("SELECT * FROM comp_propria_item WHERE comp_id=? ORDER BY ordem, id", (comp_id,)):
        _, row = orcamento.localizar(con, it["base"], it["codigo"])
        preco = row["preco_ref"] if row else None
        total = round(it["coeficiente"] * preco + 1e-9, 2) if preco is not None else None
        if total is None:
            faltando += 1
        else:
            custo += total
            refs.add(fmt_ref(row))
        itens.append(dict(it, preco=preco, total=total, referencia=fmt_ref(row) if row else None))
    return dict(comp=dict(comp), itens=itens, custo=round(custo, 2), faltando=faltando, refs=sorted(refs))


def listar(con):
    saida = []
    for c in con.execute("SELECT id FROM comp_propria ORDER BY codigo").fetchall():
        r = resumo(con, c["id"])
        saida.append(dict(r["comp"], custo=r["custo"], n=len(r["itens"]), faltando=r["faltando"]))
    return saida


def buscar(con, q, limite=20):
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
        r = resumo(con, cid)
        out.append(dict(r["comp"], custo=r["custo"], faltando=r["faltando"]))
    return out


def adicionar_item(con, comp_id, base, codigo, coeficiente=1.0):
    """Inclui insumo/composição SINAPI ou SETOP. Retorna (item_id, None) ou (None, erro)."""
    from app import orcamento
    base = (base or "").strip().upper()
    if base not in ("SINAPI", "SETOP"):
        return None, f"{base} {codigo}: só itens SINAPI ou SETOP podem compor uma composição própria"
    tipo, row = orcamento.localizar(con, base, codigo)
    if not tipo:
        return None, f"{base} {codigo}: não encontrado nas referências importadas"
    ordem = con.execute("SELECT coalesce(max(ordem),0)+1 FROM comp_propria_item WHERE comp_id=?", (comp_id,)).fetchone()[0]
    cur = con.execute(
        """INSERT INTO comp_propria_item (comp_id, ordem, base, tipo, codigo, descricao, unidade, coeficiente)
           VALUES (?,?,?,?,?,?,?,?)""",
        (comp_id, ordem, base, tipo, row["codigo"], row["descricao"], row["unidade"], float(coeficiente)))
    _tocar(con, comp_id)
    return cur.lastrowid, None


def criar(con, descricao, unidade="UN", obs="", itens=()):
    """itens: [(base, codigo, coeficiente), ...]. Retorna (id, codigo, erros)."""
    codigo = proximo_codigo(con)
    cur = con.execute("INSERT INTO comp_propria (codigo, descricao, unidade, obs) VALUES (?,?,?,?)",
                      (codigo, descricao.strip().upper(), (unidade or "UN").strip().upper(), (obs or "").strip()))
    erros = []
    for base, cod, coef in itens:
        _, erro = adicionar_item(con, cur.lastrowid, base, cod, coef)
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


def substituir_itens(con, comp_id, itens):
    con.execute("DELETE FROM comp_propria_item WHERE comp_id=?", (comp_id,))
    erros = []
    for base, cod, coef in itens:
        _, erro = adicionar_item(con, comp_id, base, cod, coef)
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


def para_orcamento(con, codigo):
    """Linha no formato de orcamento.localizar, com preço e analítica congelados para o orçamento."""
    c = obter(con, codigo=codigo)
    if not c:
        return None
    r = resumo(con, c["id"])
    extra = dict(propria=True, custo=r["custo"], refs=r["refs"], itens=[
        dict(base=i["base"], codigo=i["codigo"], descricao=i["descricao"], unidade=i["unidade"],
             coeficiente=i["coeficiente"], preco=i["preco"], total=i["total"]) for i in r["itens"]])
    return dict(base=BASE, codigo=c["codigo"], descricao=c["descricao"], unidade=c["unidade"],
                preco_ref=r["custo"] if r["itens"] and not r["faltando"] else None,
                referencia="Própria · " + ("; ".join(r["refs"]) or "sem itens"),
                extra=json.dumps(extra, ensure_ascii=False), faltando=r["faltando"], n_itens=len(r["itens"]))
