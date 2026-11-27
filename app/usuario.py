"""Rotas do usuário: cesta/orçamento (+ Excel), favoritos, cadernos técnicos e importação."""
import io
import threading

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse

from app import db, orcamento
from app.web import SOURCE_DIR, get_con, obter_cesta_ativa, templates
from importers import cadernos as imp_cadernos
from importers import setop as imp_setop
from importers import sinapi as imp_sinapi

router = APIRouter()
COOKIE_ANO = 60 * 60 * 24 * 365


def _item_cadastro(con, tipo, item_id):
    tabela, campo_preco = ("composicao", "custo") if tipo == "C" else ("insumo", "preco")
    row = con.execute(
        f"""SELECT t.codigo, t.descricao, t.unidade, t.{campo_preco} AS preco_ref, r.*
            FROM {tabela} t JOIN referencia r ON r.id=t.ref_id WHERE t.id=?""", (item_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Item não encontrado")
    return row


def _com_cookie(resp, cesta_id):
    resp.set_cookie("cesta_id", str(cesta_id), max_age=COOKIE_ANO, samesite="lax")
    return resp


# ================================================================ cesta
@router.post("/cesta/adicionar")
def cesta_adicionar(request: Request, tipo: str = Form(...), item_id: int = Form(...), con=Depends(get_con)):
    cesta = obter_cesta_ativa(con, request)
    it = _item_cadastro(con, tipo, item_id)
    with con:
        orcamento.adicionar(con, cesta["id"], tipo, it)
    return _com_cookie(JSONResponse(dict(n=cesta["n"] + 1, nome=cesta["nome"])), cesta["id"])


@router.get("/", response_class=HTMLResponse)
def lista_orcamentos(request: Request, con=Depends(get_con)):
    ativa = obter_cesta_ativa(con, request, criar=False)
    return templates.TemplateResponse(request, "orcamentos.html", dict(
        orcamentos=orcamento.listar(con), ativa_id=ativa["id"] if ativa else None))


@router.get("/cesta")
def cesta_antiga(id: int | None = None):
    return RedirectResponse(f"/orcamento?id={id}" if id else "/orcamento", status_code=303)


@router.get("/orcamento", response_class=HTMLResponse)
def cesta_pagina(request: Request, id: int | None = None, con=Depends(get_con)):
    cesta = None
    if id:
        cesta = con.execute("SELECT * FROM cesta WHERE id=?", (id,)).fetchone()
    cesta = dict(cesta) if cesta else obter_cesta_ativa(con, request)
    itens = con.execute("SELECT * FROM cesta_item WHERE cesta_id=? ORDER BY ordem", (cesta["id"],)).fetchall()
    cestas = con.execute(
        """SELECT c.*, (SELECT count(*) FROM cesta_item i WHERE i.cesta_id=c.id) n
           FROM cesta c ORDER BY c.atualizado_em DESC""").fetchall()
    resp = templates.TemplateResponse(request, "cesta.html", dict(cesta=cesta, itens=itens, cestas=cestas,
                                                                  status_lista=orcamento.STATUS))
    return _com_cookie(resp, cesta["id"])


@router.post("/cesta/nova")
def cesta_nova(nome: str = Form(""), cliente: str = Form(""), bdi: str = Form(""), con=Depends(get_con)):
    n = con.execute("SELECT count(*) FROM cesta").fetchone()[0]
    with con:
        cur = con.execute("INSERT INTO cesta (nome, cliente, bdi) VALUES (?,?,?)",
                          (nome.strip() or f"Orçamento {n + 1}", cliente.strip(), _num_form(bdi) or 0))
    return _com_cookie(RedirectResponse(f"/orcamento?id={cur.lastrowid}", status_code=303), cur.lastrowid)


@router.post("/cesta/{cesta_id}/duplicar")
def cesta_duplicar(cesta_id: int, con=Depends(get_con)):
    try:
        with con:
            novo = orcamento.duplicar(con, cesta_id)
    except KeyError:
        raise HTTPException(404)
    return _com_cookie(RedirectResponse(f"/orcamento?id={novo}", status_code=303), novo)


@router.post("/cesta/{cesta_id}/ativar")
def cesta_ativar(cesta_id: int):
    return _com_cookie(RedirectResponse(f"/orcamento?id={cesta_id}", status_code=303), cesta_id)


@router.post("/cesta/{cesta_id}/editar")
def cesta_editar(cesta_id: int, nome: str = Form(None), bdi: str = Form(None), cliente: str = Form(None),
                 obs: str = Form(None), status: str = Form(None), con=Depends(get_con)):
    with con:
        if nome is not None and nome.strip():
            con.execute("UPDATE cesta SET nome=? WHERE id=?", (nome.strip(), cesta_id))
        if cliente is not None:
            con.execute("UPDATE cesta SET cliente=? WHERE id=?", (cliente.strip(), cesta_id))
        if obs is not None:
            con.execute("UPDATE cesta SET obs=? WHERE id=?", (obs.strip(), cesta_id))
        if status in orcamento.STATUS:
            con.execute("UPDATE cesta SET status=? WHERE id=?", (status, cesta_id))
        if bdi is not None:
            con.execute("UPDATE cesta SET bdi=? WHERE id=?", (_num_form(bdi) or 0, cesta_id))
        orcamento.tocar(con, cesta_id)
    return JSONResponse({"ok": True})


@router.post("/cesta/{cesta_id}/excluir")
def cesta_excluir(cesta_id: int, con=Depends(get_con)):
    with con:
        con.execute("DELETE FROM cesta WHERE id=?", (cesta_id,))
    resp = RedirectResponse("/", status_code=303)
    resp.delete_cookie("cesta_id")
    return resp


@router.post("/cesta/item/{item_id}")
def cesta_item_editar(item_id: int, quantidade: str = Form(None), preco: str = Form(None), con=Depends(get_con)):
    row = con.execute("SELECT cesta_id FROM cesta_item WHERE id=?", (item_id,)).fetchone()
    if not row:
        raise HTTPException(404)
    with con:
        if quantidade is not None:
            con.execute("UPDATE cesta_item SET quantidade=? WHERE id=?", (_num_form(quantidade) or 0, item_id))
        if preco is not None:
            con.execute("UPDATE cesta_item SET preco=? WHERE id=?", (_num_form(preco), item_id))
        orcamento.tocar(con, row["cesta_id"])
    return JSONResponse({"ok": True})


@router.post("/cesta/item/{item_id}/remover")
def cesta_item_remover(item_id: int, con=Depends(get_con)):
    with con:
        con.execute("DELETE FROM cesta_item WHERE id=?", (item_id,))
    return JSONResponse({"ok": True})


@router.post("/cesta/item/{item_id}/mover")
def cesta_item_mover(item_id: int, direcao: int = Form(...), con=Depends(get_con)):
    """Troca a ordem com o vizinho de cima (-1) ou de baixo (+1)."""
    it = con.execute("SELECT * FROM cesta_item WHERE id=?", (item_id,)).fetchone()
    if not it:
        raise HTTPException(404)
    op, ordem = ("<", "DESC") if direcao < 0 else (">", "ASC")
    viz = con.execute(f"SELECT * FROM cesta_item WHERE cesta_id=? AND ordem {op} ? ORDER BY ordem {ordem} LIMIT 1",
                      (it["cesta_id"], it["ordem"])).fetchone()
    if viz:
        with con:
            con.execute("UPDATE cesta_item SET ordem=? WHERE id=?", (viz["ordem"], it["id"]))
            con.execute("UPDATE cesta_item SET ordem=? WHERE id=?", (it["ordem"], viz["id"]))
    return JSONResponse({"ok": True})


def _num_form(s):
    s = (s or "").strip()
    if not s:
        return None
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


@router.get("/cesta/{cesta_id}/excel")
def cesta_excel(cesta_id: int, con=Depends(get_con)):
    try:
        dados, nome = orcamento.gerar_excel(con, cesta_id)
    except KeyError:
        raise HTTPException(404)
    return StreamingResponse(io.BytesIO(dados), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f'attachment; filename="{nome}"'})


# ================================================================ favoritos
@router.post("/favorito")
def favorito(tipo: str = Form(...), item_id: int = Form(...), con=Depends(get_con)):
    it = _item_cadastro(con, tipo, item_id)
    with con:
        apagou = con.execute("DELETE FROM favorito WHERE base=? AND codigo=?", (it["base"], it["codigo"])).rowcount
        if not apagou:
            con.execute("INSERT INTO favorito (base, codigo, tipo, descricao) VALUES (?,?,?,?)",
                        (it["base"], it["codigo"], tipo, it["descricao"]))
    return JSONResponse({"favorito": not apagou})


# ================================================================ cadernos técnicos
@router.get("/caderno/{arquivo}")
def caderno(arquivo: str):
    pasta = (SOURCE_DIR / "Cadernos Técnicos").resolve()
    caminho = (pasta / arquivo).resolve()
    if caminho.parent != pasta or caminho.suffix.lower() != ".pdf" or not caminho.is_file():
        raise HTTPException(404, "Caderno não encontrado")
    return FileResponse(caminho, media_type="application/pdf",
                        headers={"Content-Disposition": f'inline; filename="{caminho.name}"'})


# ================================================================ importação
_status = {"rodando": False, "log": []}


def _pastas_importaveis():
    """Subpastas de Source/ reconhecidas como SINAPI ou SETOP."""
    pastas = []
    for p in sorted(SOURCE_DIR.iterdir()) if SOURCE_DIR.is_dir() else []:
        if not p.is_dir():
            continue
        if any(p.glob("*Composicoes_Analitico*.xlsx")):
            uf, mes, des = imp_sinapi.deduzir_metadados(next(p.glob("*Composicoes_Analitico*.xlsx")))
            pastas.append(dict(nome=p.name, base="SINAPI", info=f"{uf or '?'} {mes or '?'} {'Des.' if des else 'Não des.'}"))
        elif any(p.glob("*_XLS_SERVICOS.xlsx")):
            reg, mes, des = imp_setop.deduzir_metadados(next(p.glob("*_XLS_SERVICOS.xlsx")))
            pastas.append(dict(nome=p.name, base="SETOP", info=f"{reg or '?'} {mes or '?'} {'Des.' if des else 'Não des.'}"))
    return pastas


def _rodar(tarefa, *args):
    """Executa uma importação em segundo plano, guardando o log para a tela."""
    _status.update(rodando=True, log=[])
    log = _status["log"].append
    try:
        con = db.connect(check_same_thread=False)
        tarefa(*args, con=con, log=log)
        con.close()
        log("✔ Concluído")
    except Exception as e:
        log(f"✖ Erro: {e}")
    finally:
        _status["rodando"] = False


@router.get("/importar", response_class=HTMLResponse)
def importar_pagina(request: Request, con=Depends(get_con)):
    refs = con.execute(
        """SELECT r.*, (SELECT count(*) FROM composicao c WHERE c.ref_id=r.id) n_comp,
                  (SELECT count(*) FROM insumo i WHERE i.ref_id=r.id) n_ins
           FROM referencia r ORDER BY base, mes_ano DESC""").fetchall()
    n_cad = con.execute("SELECT count(DISTINCT codigo) FROM caderno_ref").fetchone()[0]
    return templates.TemplateResponse(request, "importar.html", dict(
        refs=refs, pastas=_pastas_importaveis(), n_cad=n_cad, status=_status))


@router.post("/importar")
def importar(pasta: str = Form(...), uf: str = Form("")):
    if _status["rodando"]:
        raise HTTPException(409, "Já existe uma importação em andamento")
    alvo = next((p for p in _pastas_importaveis() if p["nome"] == pasta), None)
    if not alvo:
        raise HTTPException(400, "Pasta não reconhecida")
    caminho = SOURCE_DIR / alvo["nome"]
    if alvo["base"] == "SINAPI":
        threading.Thread(target=_rodar, args=(imp_sinapi.importar, caminho, uf.strip().upper() or None), daemon=True).start()
    else:
        threading.Thread(target=_rodar, args=(imp_setop.importar, caminho, uf.strip().upper() or "MG"), daemon=True).start()
    return RedirectResponse("/importar", status_code=303)


@router.post("/importar/cadernos")
def importar_cadernos():
    if _status["rodando"]:
        raise HTTPException(409, "Já existe uma importação em andamento")
    threading.Thread(target=_rodar, args=(imp_cadernos.importar, SOURCE_DIR / "Cadernos Técnicos"), daemon=True).start()
    return RedirectResponse("/importar", status_code=303)


@router.get("/importar/status")
def importar_status():
    return JSONResponse(_status)


@router.post("/referencia/{ref_id}/excluir")
def referencia_excluir(ref_id: int, con=Depends(get_con)):
    with con:
        con.execute("DELETE FROM busca WHERE ref_id=?", (ref_id,))
        con.execute("DELETE FROM referencia WHERE id=?", (ref_id,))
    return RedirectResponse("/importar", status_code=303)
