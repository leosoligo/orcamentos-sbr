"""Servidor web: busca e detalhe de composições/insumos SINAPI e SETOP.

Executar:  python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
"""
import json
import sqlite3

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app import auth, db, proprias, refs, search, usuario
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


@app.exception_handler(sqlite3.IntegrityError)
async def recusado_pelo_banco(request, erro):
    """Orçamento finalizado (travas em db.py): o navegador mostra o aviso."""
    if "finalizado" not in str(erro):
        raise erro
    return JSONResponse({"detail": str(erro)}, status_code=422)


app.middleware("http")(auth.middleware)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
app.include_router(usuario.router)

with db.connect() as _con:
    db.init_db(_con)


def _contexto_busca(con, q, base, ref, tipo, unidade, classe, pagina, modo="", cesta_id=None):
    """Preços da data-base do orçamento (busca dentro dele) ou, na Consulta, da referência padrão;
    `ref` (chave SINAPI) troca o mês/estado só nesta consulta."""
    cesta = con.execute("SELECT * FROM cesta WHERE id=?", (cesta_id,)).fetchone() if cesta_id else None
    ctx_base = refs.contexto(con, cesta)
    ctx = refs.contexto(con, cesta, ref)
    dupla = None
    if not modo:  # Consulta: os dois regimes de encargos lado a lado
        ctx_base["SINAPI"], ctx["SINAPI"] = (refs.para_consulta(con, x["SINAPI"]) for x in (ctx_base, ctx))
        dupla = refs.par(con, ctx["SINAPI"])
    ref_ids = [r["id"] for b, r in ctx.items() if r and (not base or b == base)]
    por_pagina = 50
    pagina = max(1, pagina)
    if base == proprias.BASE:
        total, linhas = 0, []
    else:
        total, linhas = search.buscar(con, q, ref_ids, tipo, unidade, classe,
                                      limite=por_pagina, offset=(pagina - 1) * por_pagina)
    # composições próprias entram no topo da 1ª página (não no editor de próprias: sem aninhamento)
    lista_proprias = []
    if q and modo != "propria" and base in ("", proprias.BASE) and tipo in ("", "C") and pagina == 1:
        lista_proprias = proprias.buscar(con, q, ctx=ctx)
        if dupla and lista_proprias:
            des = {p["id"]: p["custo"] for p in proprias.buscar(con, q, ctx=dict(ctx, SINAPI=dupla[1]))}
            lista_proprias = [dict(p, custo_des=des[p["id"]]) for p in lista_proprias]
    tk = search.tokens(q)
    resultados = [dict(r, desc_hl=search.marcar(r["descricao"], tk)) for r in linhas]
    if dupla:
        for t in ("C", "I"):
            des = refs.precos(con, dupla[1], t, [r["codigo"] for r in resultados if r["base"] == "SINAPI" and r["tipo"] == t])
            for r in resultados:
                if r["base"] == "SINAPI" and r["tipo"] == t:
                    r.update(dois=True, preco_des=des.get(r["codigo"]))
    return dict(q=q, base=base, ref=ref, tipo=tipo, unidade=unidade, classe=classe, pagina=pagina, modo=modo,
                total=total + len(lista_proprias), proprias=lista_proprias, resultados=resultados, por_pagina=por_pagina,
                paginas=(total + por_pagina - 1) // por_pagina,
                ctx=ctx, dupla=dupla, ref_sinapi=ctx["SINAPI"], ref_padrao=ctx_base["SINAPI"], classes=search.classes(con, ref_ids),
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
           classe: str = "", pagina: int = 1, modo: str = "", cesta: int | None = None, con=Depends(get_con)):
    ctx = _contexto_busca(con, q, base, ref, tipo, unidade, classe, pagina, modo, cesta)
    return templates.TemplateResponse(request, "_resultados.html", ctx)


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


def _obter(con, tabela, id_):
    row = con.execute(f"SELECT * FROM {tabela} WHERE id=?", (id_,)).fetchone()
    if not row:
        raise HTTPException(404, "Item não encontrado")
    ref = con.execute("SELECT * FROM referencia WHERE id=?", (row["ref_id"],)).fetchone()
    return row, ref


def _dois_regimes(con, tabela, row, ref):
    """(linha, ref, linha desonerada, ref desonerada): a Consulta mostra os dois preços e parte do não desonerado.
    Sem o par importado, devolve o item como está e None nos dois últimos."""
    dupla = refs.par(con, ref)
    if dupla:
        a, b = (con.execute(f"SELECT * FROM {tabela} WHERE ref_id=? AND codigo=?", (r["id"], row["codigo"])).fetchone() for r in dupla)
        if a and b:
            return a, dupla[0], b, dupla[1]
    return row, ref, None, None


def _itens_dois(con, comp, ref, comp_d, ref_d):
    """Itens da composição, com preco_d e custo_d (desonerado) quando há o par. Retorna (itens, tem os dois)."""
    itens = refs.itens(con, comp, ref)
    if not comp_d:
        return itens, False
    outros = refs.itens(con, comp_d, ref_d)
    if [(i["tipo_item"], i["codigo"], i["coeficiente"]) for i in itens] != [(i["tipo_item"], i["codigo"], i["coeficiente"]) for i in outros]:
        return itens, False
    return [dict(i, preco_d=o["preco_unit"], custo_d=o["custo"]) for i, o in zip(itens, outros)], True


def _usado_em(con, ref, ref_d, codigo, tipo_item):
    linhas = refs.usado_em(con, ref, codigo, tipo_item)
    des = refs.precos(con, ref_d, "C", [p["codigo"] for p in linhas]) if ref_d else {}
    return [dict(p, custo_d=des.get(p["codigo"])) for p in linhas]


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
    comp, ref, comp_d, ref_d = _dois_regimes(con, "composicao", comp, ref)
    itens, dois = _itens_dois(con, comp, ref, comp_d, ref_d)
    modo_caderno, cadernos = _cadernos(con, comp) if ref["base"] == "SINAPI" else (None, [])
    return templates.TemplateResponse(request, "composicao.html", dict(
        c=comp, ref=ref, cd=comp_d, dois=dois, extra_d=json.loads(comp_d["extra"]) if comp_d and comp_d["extra"] else {}, extra=json.loads(comp["extra"]) if comp["extra"] else {},
        grupos=_grupos(ref, itens), usado_em=_usado_em(con, ref, ref_d, comp["codigo"], "COMPOSICAO"),
        favorito=_visitado(con, ref["base"], comp["codigo"], "C", comp["descricao"]),
        cadernos=cadernos, modo_caderno=modo_caderno))


@app.get("/c/{comp_id}/itens", response_class=HTMLResponse)
def composicao_itens(request: Request, comp_id: int, nivel: int = 1, dois: bool = False, con=Depends(get_con)):
    """dois=1: preços com e sem desoneração (Consulta). Dentro do orçamento, só os do regime dele."""
    comp, ref = _obter(con, "composicao", comp_id)
    comp, ref, comp_d, ref_d = _dois_regimes(con, "composicao", comp, ref) if dois else (comp, ref, None, None)
    itens, dois = _itens_dois(con, comp, ref, comp_d, ref_d)
    return templates.TemplateResponse(request, "_itens.html", dict(
        c=comp, ref=ref, grupos=_grupos(ref, itens), dois=dois, nivel=nivel))


@app.get("/i/{insumo_id}", response_class=HTMLResponse)
def insumo(request: Request, insumo_id: int, con=Depends(get_con)):
    ins, ref = _obter(con, "insumo", insumo_id)
    ins, ref, ins_d, ref_d = _dois_regimes(con, "insumo", ins, ref)
    familia = refs.familia(con, ref, ins["codigo"])
    des = refs.precos(con, ref_d, "I", [f["representado"] for f in familia]) if ref_d else {}
    familia = [dict(f, preco_d=des.get(f["representado"])) for f in familia]
    return templates.TemplateResponse(request, "insumo.html", dict(
        i=ins, ref=ref, id_d=ins_d, familia=familia, usado_em=_usado_em(con, ref, ref_d, ins["codigo"], "INSUMO"),
        favorito=_visitado(con, ref["base"], ins["codigo"], "I", ins["descricao"])))


@app.get("/ir/{ref_id}/{codigo}")
def ir(ref_id: int, codigo: str, con=Depends(get_con)):
    """Abre um código qualquer (composição ou insumo) de uma referência."""
    for tabela, rota in (("composicao", "c"), ("insumo", "i")):
        row = con.execute(f"SELECT id FROM {tabela} WHERE ref_id=? AND codigo=?", (ref_id, codigo)).fetchone()
        if row:
            return RedirectResponse(f"{PREFIXO}/{rota}/{row['id']}")
    raise HTTPException(404, "Código não encontrado")


def _pagina_item(con, base, codigo, ref):
    for tabela, rota in (("composicao", "c"), ("insumo", "i")):
        row = con.execute(f"SELECT id FROM {tabela} WHERE ref_id=? AND codigo=?", (ref["id"], codigo)).fetchone() if ref else None
        if row:
            return f"{PREFIXO}/{rota}/{row['id']}"
    return None


@app.get("/trocar/{codigo}")
def trocar(codigo: str, ref: str, de: int, con=Depends(get_con)):
    """Mesmo código SINAPI em outro mês/estado (seletor da página do item). Se não existe lá, volta avisando."""
    destino = _pagina_item(con, "SINAPI", codigo, refs.por_chave(con, ref))
    if destino:
        return RedirectResponse(destino)
    volta = _pagina_item(con, "SINAPI", codigo, con.execute("SELECT * FROM referencia WHERE id=?", (de,)).fetchone())
    if not volta:
        raise HTTPException(404, "Código não encontrado")
    return RedirectResponse(volta + "?ausente=1")


@app.get("/abrir/{base}/{codigo}")
def abrir(base: str, codigo: str, cesta: int | None = None, ref: str = "", con=Depends(get_con)):
    """Abre base+código na data-base do orçamento (`cesta`) ou na referência padrão. Se o código não
    existe nela, mostra o de outro mês (a página informa qual referência está sendo exibida)."""
    if base.upper() == proprias.BASE:
        c = proprias.obter(con, codigo=codigo)
        if c:
            return RedirectResponse(f"{PREFIXO}/propria/{c['id']}")
        raise HTTPException(404, "Composição própria não encontrada")
    c = con.execute("SELECT * FROM cesta WHERE id=?", (cesta,)).fetchone() if cesta else None
    atual = refs.contexto(con, c, ref).get(base)
    outras = con.execute("SELECT * FROM referencia WHERE base=? ORDER BY uf=? DESC, mes_ano DESC, desonerado",
                         (base, atual["uf"] if atual else "MG")).fetchall()
    for k, r in enumerate([atual, *outras]):
        destino = _pagina_item(con, base, codigo, r)
        if destino:
            return RedirectResponse(destino + ("?outra=1" if k else ""))
    raise HTTPException(404, "Código não encontrado nas referências importadas")
