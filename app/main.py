"""Servidor web: busca e detalhe de composições/insumos SINAPI e SETOP.

Executar:  python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
"""
import json

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app import auth, db, proprias, search, usuario
from app.web import BASE_DIR, PREFIXO, get_con, templates

app = FastAPI(title="Consulta Referências", docs_url=None, redoc_url=None)


async def asgi(scope, receive, send):
    """Ponto de entrada do servidor: o app responde sob PREFIXO; "/" redireciona para lá."""
    if scope["type"] in ("http", "websocket"):
        path = scope["path"]
        if path == PREFIXO or path.startswith(PREFIXO + "/"):
            novo = path[len(PREFIXO):] or "/"
            scope = dict(scope, path=novo, raw_path=novo.encode())
        elif scope["type"] == "http":
            await RedirectResponse(PREFIXO + "/")(scope, receive, send)
            return
    await app(scope, receive, send)
app.middleware("http")(auth.middleware)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
app.include_router(usuario.router)

with db.connect() as _con:
    db.init_db(_con)


def _refs_selecionadas(con, base: str, ref: str):
    """Referência específica (ref=id) ou as mais recentes, opcionalmente de uma base."""
    todas = con.execute("SELECT * FROM referencia ORDER BY base, mes_ano DESC").fetchall()
    if ref.isdigit():
        return todas, [int(ref)]
    ativas = search.referencias_ativas(con)
    return todas, [r["id"] for r in ativas if not base or r["base"] == base]


def _contexto_busca(con, q, base, ref, tipo, unidade, classe, pagina, modo=""):
    todas, ref_ids = _refs_selecionadas(con, base, ref)
    por_pagina = 50
    pagina = max(1, pagina)
    if base == proprias.BASE:
        total, linhas = 0, []
    else:
        total, linhas = search.buscar(con, q, ref_ids, tipo, unidade, classe,
                                      limite=por_pagina, offset=(pagina - 1) * por_pagina)
    # composições próprias entram no topo da 1ª página (não no editor de próprias: sem aninhamento)
    lista_proprias = []
    if q and modo != "propria" and base in ("", proprias.BASE) and tipo in ("", "C") and pagina == 1 and not ref.isdigit():
        lista_proprias = proprias.buscar(con, q)
    tk = search.tokens(q)
    resultados = [dict(r, desc_hl=search.marcar(r["descricao"], tk)) for r in linhas]
    return dict(q=q, base=base, ref=ref, tipo=tipo, unidade=unidade, classe=classe, pagina=pagina, modo=modo,
                total=total + len(lista_proprias), proprias=lista_proprias, resultados=resultados, por_pagina=por_pagina,
                paginas=(total + por_pagina - 1) // por_pagina,
                referencias=todas, classes=search.classes(con, ref_ids),
                favoritos=con.execute("SELECT * FROM favorito ORDER BY base, codigo").fetchall() if not q else [],
                recentes=con.execute("SELECT * FROM recente ORDER BY visto_em DESC LIMIT 12").fetchall() if not q else [])


# ---------------------------------------------------------------- rotas
@app.get("/pesquisa", response_class=HTMLResponse)
def index(request: Request, q: str = "", base: str = "", ref: str = "", tipo: str = "", unidade: str = "",
          classe: str = "", pagina: int = 1, con=Depends(get_con)):
    ctx = _contexto_busca(con, q, base, ref, tipo, unidade, classe, pagina)
    return templates.TemplateResponse(request, "index.html", ctx)


@app.get("/buscar", response_class=HTMLResponse)
def buscar(request: Request, q: str = "", base: str = "", ref: str = "", tipo: str = "", unidade: str = "",
           classe: str = "", pagina: int = 1, modo: str = "", con=Depends(get_con)):
    ctx = _contexto_busca(con, q, base, ref, tipo, unidade, classe, pagina, modo)
    return templates.TemplateResponse(request, "_resultados.html", ctx)


def _itens(con, comp):
    """Itens da composição com o id do cadastro (para link/expansão)."""
    return con.execute(
        """SELECT i.*, c2.id AS comp_id, n.id AS insumo_id
           FROM comp_item i
           LEFT JOIN composicao c2 ON i.tipo_item='COMPOSICAO' AND c2.ref_id=? AND c2.codigo=i.codigo
           LEFT JOIN insumo n      ON i.tipo_item='INSUMO'     AND n.ref_id=?  AND n.codigo=i.codigo
           WHERE i.composicao_id=? ORDER BY i.ordem""",
        (comp["ref_id"], comp["ref_id"], comp["id"]),
    ).fetchall()


def _grupos(ref, itens):
    """SETOP agrupa pelas seções do relatório; SINAPI por tipo de item."""
    grupos = {}
    for it in itens:
        if ref["base"] == "SETOP":
            nome = it["grupo"]
        else:
            nome = "Composições auxiliares" if it["tipo_item"] == "COMPOSICAO" else "Insumos"
        grupos.setdefault(nome, []).append(it)
    return grupos


def _usado_em(con, ref_id, codigo):
    return con.execute(
        """SELECT p.id, p.codigo, p.descricao, p.unidade, p.custo, i.coeficiente
           FROM comp_item i JOIN composicao p ON p.id = i.composicao_id
           WHERE p.ref_id=? AND i.codigo=? ORDER BY p.codigo LIMIT 300""",
        (ref_id, codigo),
    ).fetchall()


def _obter(con, tabela, id_):
    row = con.execute(f"SELECT * FROM {tabela} WHERE id=?", (id_,)).fetchone()
    if not row:
        raise HTTPException(404, "Item não encontrado")
    ref = con.execute("SELECT * FROM referencia WHERE id=?", (row["ref_id"],)).fetchone()
    return row, ref


def _visitado(con, base, codigo, tipo, descricao):
    """Registra em 'recentes' e informa se é favorito."""
    with con:
        con.execute("INSERT OR REPLACE INTO recente (base, codigo, tipo, descricao) VALUES (?,?,?,?)",
                    (base, codigo, tipo, descricao))
        con.execute("DELETE FROM recente WHERE rowid NOT IN (SELECT rowid FROM recente ORDER BY visto_em DESC LIMIT 30)")
    return con.execute("SELECT 1 FROM favorito WHERE base=? AND codigo=?", (base, codigo)).fetchone() is not None


def _cadernos(con, comp):
    """Cadernos técnicos da composição: a ficha própria; sem ficha, onde é citada;
    sem citação, o caderno das composições irmãs (mesmo tipo/classe) — os cadernos
    podem ser de edição mais nova que a base e não trazer todos os códigos."""
    rows = con.execute(
        "SELECT arquivo, pagina, principal FROM caderno_ref WHERE codigo=? ORDER BY principal DESC, arquivo, pagina",
        (comp["codigo"],)).fetchall()
    fichas = [r for r in rows if r["principal"]]
    if fichas:
        return "ficha", fichas[:4]
    if rows:
        return "citada", rows[:4]
    for campo in ("tipo", "classe"):
        if not comp[campo]:
            continue
        rel = con.execute(
            f"""SELECT x.arquivo, 1 AS pagina, count(*) n FROM composicao s
                JOIN caderno_ref x ON x.codigo = s.codigo AND x.principal = 1
                WHERE s.ref_id=? AND s.{campo}=? GROUP BY x.arquivo ORDER BY n DESC LIMIT 2""",
            (comp["ref_id"], comp[campo])).fetchall()
        if rel:
            return "relacionado", rel
    return None, []


@app.get("/c/{comp_id}", response_class=HTMLResponse)
def composicao(request: Request, comp_id: int, con=Depends(get_con)):
    comp, ref = _obter(con, "composicao", comp_id)
    itens = _itens(con, comp)
    modo_caderno, cadernos = _cadernos(con, comp) if ref["base"] == "SINAPI" else (None, [])
    return templates.TemplateResponse(request, "composicao.html", dict(
        c=comp, ref=ref, extra=json.loads(comp["extra"]) if comp["extra"] else {},
        grupos=_grupos(ref, itens), usado_em=_usado_em(con, ref["id"], comp["codigo"]),
        favorito=_visitado(con, ref["base"], comp["codigo"], "C", comp["descricao"]),
        cadernos=cadernos, modo_caderno=modo_caderno))


@app.get("/c/{comp_id}/itens", response_class=HTMLResponse)
def composicao_itens(request: Request, comp_id: int, nivel: int = 1, con=Depends(get_con)):
    comp, ref = _obter(con, "composicao", comp_id)
    return templates.TemplateResponse(request, "_itens.html", dict(
        c=comp, ref=ref, grupos=_grupos(ref, _itens(con, comp)), nivel=nivel))


@app.get("/i/{insumo_id}", response_class=HTMLResponse)
def insumo(request: Request, insumo_id: int, con=Depends(get_con)):
    ins, ref = _obter(con, "insumo", insumo_id)
    familia = con.execute(
        """SELECT f.*, n.id AS insumo_id, n.preco FROM familia_insumo f
           LEFT JOIN insumo n ON n.ref_id=f.ref_id AND n.codigo=f.representado
           WHERE f.ref_id=? AND f.representativo = (
               SELECT representativo FROM familia_insumo WHERE ref_id=? AND representado=? LIMIT 1)
           ORDER BY f.categoria DESC, f.representado""",
        (ref["id"], ref["id"], ins["codigo"]),
    ).fetchall()
    return templates.TemplateResponse(request, "insumo.html", dict(
        i=ins, ref=ref, familia=familia, usado_em=_usado_em(con, ref["id"], ins["codigo"]),
        favorito=_visitado(con, ref["base"], ins["codigo"], "I", ins["descricao"])))


@app.get("/ir/{ref_id}/{codigo}")
def ir(ref_id: int, codigo: str, con=Depends(get_con)):
    """Abre um código qualquer (composição ou insumo) de uma referência."""
    for tabela, rota in (("composicao", "c"), ("insumo", "i")):
        row = con.execute(f"SELECT id FROM {tabela} WHERE ref_id=? AND codigo=?", (ref_id, codigo)).fetchone()
        if row:
            return RedirectResponse(f"{PREFIXO}/{rota}/{row['id']}")
    raise HTTPException(404, "Código não encontrado")


@app.get("/abrir/{base}/{codigo}")
def abrir(base: str, codigo: str, con=Depends(get_con)):
    """Abre base+código na referência mais recente que o contém (favoritos, recentes, cesta)."""
    if base.upper() == proprias.BASE:
        c = proprias.obter(con, codigo=codigo)
        if c:
            return RedirectResponse(f"{PREFIXO}/propria/{c['id']}")
        raise HTTPException(404, "Composição própria não encontrada")
    for tabela, rota in (("composicao", "c"), ("insumo", "i")):
        row = con.execute(
            f"""SELECT t.id FROM {tabela} t JOIN referencia r ON r.id=t.ref_id
                WHERE r.base=? AND t.codigo=? ORDER BY r.mes_ano DESC LIMIT 1""", (base, codigo)).fetchone()
        if row:
            return RedirectResponse(f"{PREFIXO}/{rota}/{row['id']}")
    raise HTTPException(404, "Código não encontrado nas referências importadas")
