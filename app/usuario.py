"""Rotas do usuário: cesta/orçamento (+ Excel), favoritos, cadernos técnicos e importação."""
import io
import threading

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse

from app import db, orcamento, proprias
from app.web import PREFIXO, SOURCE_DIR, get_con, obter_cesta_ativa, templates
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
def cesta_adicionar(request: Request, tipo: str = Form(...), item_id: int = Form(...),
                    cesta_id: int | None = Form(None), con=Depends(get_con)):
    if cesta_id:
        request.cookies["cesta_id"] = str(cesta_id)
    cesta = obter_cesta_ativa(con, request, palpite=False)
    if not cesta:  # nenhum orçamento escolhido neste dispositivo: o navegador abre o seletor
        return JSONResponse({"escolher": True}, status_code=409)
    if tipo == "P":  # composição própria: preço e analítica congelados neste momento
        c = proprias.obter(con, item_id)
        if not c:
            raise HTTPException(404, "Composição própria não encontrada")
        tipo, it = orcamento.localizar(con, proprias.BASE, c["codigo"])
    else:
        it = _item_cadastro(con, tipo, item_id)
    with con:
        novo = orcamento.adicionar(con, cesta["id"], tipo, it)
    return _com_cookie(JSONResponse(dict(_resumo_ativo(con, cesta["id"]), item_id=novo)), cesta["id"])


def _resumo_ativo(con, cesta_id):
    c = con.execute("SELECT * FROM cesta WHERE id=?", (cesta_id,)).fetchone()
    itens = con.execute("SELECT preco, quantidade FROM cesta_item WHERE cesta_id=? AND nivel='item'", (cesta_id,)).fetchall()
    return dict(id=cesta_id, nome=c["nome"], os=c["os"], n=len(itens), total=orcamento.totais(c["bdi"], itens)[2])


@router.get("/cesta/resumo")
def cesta_resumo(request: Request, con=Depends(get_con)):
    """Lista para o seletor do topo (orçamento ativo + recentes)."""
    ativo = obter_cesta_ativa(con, request, criar=False, palpite=False)
    return JSONResponse(dict(ativo_id=ativo["id"] if ativo else None, lista=[
        dict(id=o["id"], nome=o["nome"], os=o["os"], n=o["n"], total=o["total_com"], status=o["status"])
        for o in orcamento.listar(con)]))


@router.get("/", response_class=HTMLResponse)
def lista_orcamentos(request: Request, con=Depends(get_con)):
    ativa = obter_cesta_ativa(con, request, criar=False, palpite=False)
    return templates.TemplateResponse(request, "orcamentos.html", dict(
        orcamentos=orcamento.listar(con), ativa_id=ativa["id"] if ativa else None))


@router.get("/cesta")
def cesta_antiga(id: int | None = None):
    return RedirectResponse(f"{PREFIXO}/orcamento?id={id}" if id else PREFIXO + "/orcamento", status_code=303)


@router.get("/orcamento", response_class=HTMLResponse)
def cesta_pagina(request: Request, id: int | None = None, con=Depends(get_con)):
    cesta = None
    if id:
        cesta = con.execute("SELECT * FROM cesta WHERE id=?", (id,)).fetchone()
    cesta = dict(cesta) if cesta else obter_cesta_ativa(con, request)
    itens = con.execute("SELECT * FROM cesta_item WHERE cesta_id=? ORDER BY ordem", (cesta["id"],)).fetchall()
    linhas, sem, com = orcamento.estruturar(cesta["bdi"], itens)
    titulos = [l for l in linhas if l.get("nivel") == "titulo"]
    resp = templates.TemplateResponse(request, "cesta.html", dict(cesta=cesta, itens=linhas, titulos=titulos,
                                                                  status_lista=orcamento.STATUS))
    return _com_cookie(resp, cesta["id"])


@router.post("/cesta/nova")
def cesta_nova(nome: str = Form(""), os: str = Form(""), bdi: str = Form(""), como_json: str = Form("", alias="json"),
               con=Depends(get_con)):
    n = con.execute("SELECT count(*) FROM cesta").fetchone()[0]
    with con:
        cur = con.execute("INSERT INTO cesta (nome, os, bdi) VALUES (?,?,?)",
                          (nome.strip() or f"Orçamento {n + 1}", os.strip(), _num_form(bdi) or 0))
    if como_json:  # criado pelo seletor do topo: fica ativo sem sair da página
        return _com_cookie(JSONResponse(_resumo_ativo(con, cur.lastrowid)), cur.lastrowid)
    return _com_cookie(RedirectResponse(f"{PREFIXO}/orcamento?id={cur.lastrowid}", status_code=303), cur.lastrowid)


@router.post("/cesta/{cesta_id}/duplicar")
def cesta_duplicar(cesta_id: int, con=Depends(get_con)):
    try:
        with con:
            novo = orcamento.duplicar(con, cesta_id)
    except KeyError:
        raise HTTPException(404)
    return _com_cookie(RedirectResponse(f"{PREFIXO}/orcamento?id={novo}", status_code=303), novo)


@router.post("/cesta/{cesta_id}/ativar")
def cesta_ativar(cesta_id: int, con=Depends(get_con)):
    c = con.execute("""SELECT c.nome, (SELECT count(*) FROM cesta_item i WHERE i.cesta_id=c.id AND i.nivel='item') n
                       FROM cesta c WHERE c.id=?""", (cesta_id,)).fetchone()
    if not c:
        raise HTTPException(404)
    return _com_cookie(JSONResponse(_resumo_ativo(con, cesta_id)), cesta_id)


@router.post("/cesta/{cesta_id}/editar")
def cesta_editar(cesta_id: int, nome: str = Form(None), bdi: str = Form(None), os: str = Form(None),
                 obs: str = Form(None), status: str = Form(None), con=Depends(get_con)):
    with con:
        if nome is not None and nome.strip():
            con.execute("UPDATE cesta SET nome=? WHERE id=?", (nome.strip(), cesta_id))
        if os is not None:
            con.execute("UPDATE cesta SET os=? WHERE id=?", (os.strip(), cesta_id))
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
    resp = RedirectResponse(PREFIXO + "/", status_code=303)
    resp.delete_cookie("cesta_id")
    return resp


@router.post("/cesta/{cesta_id}/incluir")
def cesta_incluir(cesta_id: int, tipo: str = Form(...), item_id: int = Form(...), titulo_id: int | None = Form(None),
                  con=Depends(get_con)):
    """Inclui pela busca da própria página do orçamento (neste orçamento, no macroitem escolhido)."""
    if not con.execute("SELECT 1 FROM cesta WHERE id=?", (cesta_id,)).fetchone():
        raise HTTPException(404)
    if tipo == "P":
        c = proprias.obter(con, item_id)
        if not c:
            raise HTTPException(404, "Composição própria não encontrada")
        tipo, it = orcamento.localizar(con, proprias.BASE, c["codigo"])
    else:
        it = _item_cadastro(con, tipo, item_id)
    with con:
        novo = orcamento.adicionar(con, cesta_id, tipo, it, titulo_id=titulo_id)
    return JSONResponse(dict(_resumo_ativo(con, cesta_id), item_id=novo))


@router.post("/cesta/{cesta_id}/titulo")
def cesta_titulo(cesta_id: int, nome: str = Form(...), con=Depends(get_con)):
    if not con.execute("SELECT 1 FROM cesta WHERE id=?", (cesta_id,)).fetchone():
        raise HTTPException(404)
    with con:
        tid = orcamento.criar_titulo(con, cesta_id, nome)
    return JSONResponse({"id": tid})


@router.post("/cesta/item/{item_id}")
def cesta_item_editar(item_id: int, quantidade: str = Form(None), preco: str = Form(None), descricao: str = Form(None),
                      con=Depends(get_con)):
    row = con.execute("SELECT cesta_id, nivel FROM cesta_item WHERE id=?", (item_id,)).fetchone()
    if not row:
        raise HTTPException(404)
    with con:
        if descricao is not None and row["nivel"] == "titulo" and descricao.strip():
            con.execute("UPDATE cesta_item SET descricao=? WHERE id=?", (descricao.strip().upper(), item_id))
        if quantidade is not None:
            con.execute("UPDATE cesta_item SET quantidade=? WHERE id=?", (_num_form(quantidade) or 0, item_id))
        if preco is not None:
            con.execute("UPDATE cesta_item SET preco=? WHERE id=?", (_num_form(preco), item_id))
        orcamento.tocar(con, row["cesta_id"])
    return JSONResponse({"ok": True})


@router.post("/cesta/item/{item_id}/remover")
def cesta_item_remover(item_id: int, grupo: str = Form(""), con=Depends(get_con)):
    with con:
        orcamento.remover(con, item_id, grupo=bool(grupo))
    return JSONResponse({"ok": True})


@router.post("/cesta/item/{item_id}/mover")
def cesta_item_mover(item_id: int, direcao: int = Form(...), con=Depends(get_con)):
    """Item: troca com o vizinho de cima (-1) ou de baixo (+1). Macroitem: move o grupo inteiro."""
    with con:
        if not orcamento.mover(con, item_id, direcao):
            raise HTTPException(404)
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
    return RedirectResponse(PREFIXO + "/importar", status_code=303)


@router.post("/importar/cadernos")
def importar_cadernos():
    if _status["rodando"]:
        raise HTTPException(409, "Já existe uma importação em andamento")
    threading.Thread(target=_rodar, args=(imp_cadernos.importar, SOURCE_DIR / "Cadernos Técnicos"), daemon=True).start()
    return RedirectResponse(PREFIXO + "/importar", status_code=303)


@router.get("/importar/status")
def importar_status():
    return JSONResponse(_status)


@router.post("/referencia/{ref_id}/excluir")
def referencia_excluir(ref_id: int, con=Depends(get_con)):
    with con:
        con.execute("DELETE FROM busca WHERE ref_id=?", (ref_id,))
        con.execute("DELETE FROM referencia WHERE id=?", (ref_id,))
    return RedirectResponse(PREFIXO + "/importar", status_code=303)


# ================================================================ composições próprias
@router.get("/proprias", response_class=HTMLResponse)
def proprias_lista(request: Request, con=Depends(get_con)):
    return templates.TemplateResponse(request, "proprias.html", dict(lista=proprias.listar(con)))


@router.post("/propria/nova")
def propria_nova(descricao: str = Form(...), unidade: str = Form("UN"), con=Depends(get_con)):
    with con:
        cid, _, _ = proprias.criar(con, descricao, unidade)
    return RedirectResponse(f"{PREFIXO}/propria/{cid}", status_code=303)


@router.get("/propria/{comp_id}", response_class=HTMLResponse)
def propria_pagina(request: Request, comp_id: int, con=Depends(get_con)):
    r = proprias.resumo(con, comp_id)
    if not r:
        raise HTTPException(404, "Composição própria não encontrada")
    return templates.TemplateResponse(request, "propria.html", r)


@router.post("/propria/{comp_id}/editar")
def propria_editar(comp_id: int, descricao: str = Form(None), unidade: str = Form(None), obs: str = Form(None),
                   con=Depends(get_con)):
    with con:
        proprias.editar(con, comp_id, descricao, unidade, obs)
    return JSONResponse({"ok": True})


@router.post("/propria/{comp_id}/item")
def propria_item_novo(comp_id: int, base: str = Form(...), codigo: str = Form(...), coeficiente: str = Form("1"),
                      con=Depends(get_con)):
    with con:
        item_id, erro = proprias.adicionar_item(con, comp_id, base, codigo, _num_form(coeficiente) or 1)
    if erro:
        raise HTTPException(400, erro)
    return JSONResponse({"ok": True, "id": item_id})


@router.post("/propria/item/{item_id}")
def propria_item_editar(item_id: int, coeficiente: str = Form(...), con=Depends(get_con)):
    row = con.execute("SELECT comp_id FROM comp_propria_item WHERE id=?", (item_id,)).fetchone()
    if not row:
        raise HTTPException(404)
    with con:
        con.execute("UPDATE comp_propria_item SET coeficiente=? WHERE id=?", (_num_form(coeficiente) or 0, item_id))
        proprias._tocar(con, row["comp_id"])
    return JSONResponse({"ok": True})


@router.post("/propria/item/{item_id}/remover")
def propria_item_remover(item_id: int, con=Depends(get_con)):
    with con:
        con.execute("DELETE FROM comp_propria_item WHERE id=?", (item_id,))
    return JSONResponse({"ok": True})


@router.post("/propria/copiar/{composicao_id}")
def propria_copiar(composicao_id: int, con=Depends(get_con)):
    """Composição própria editável a partir de uma composição oficial (SINAPI/SETOP)."""
    with con:
        novo, erro = proprias.copiar_oficial(con, composicao_id)
    if erro:
        from html import escape
        return HTMLResponse(f'<p style="font-family:sans-serif;max-width:640px;margin:3rem auto">{escape(erro)}.<br><br>'
                            f'<a href="javascript:history.back()">← Voltar</a></p>', status_code=400)
    return RedirectResponse(f"{PREFIXO}/propria/{novo}", status_code=303)


@router.post("/propria/{comp_id}/duplicar")
def propria_duplicar(comp_id: int, con=Depends(get_con)):
    if not proprias.obter(con, comp_id):
        raise HTTPException(404)
    with con:
        novo = proprias.duplicar(con, comp_id)
    return RedirectResponse(f"{PREFIXO}/propria/{novo}", status_code=303)


@router.post("/propria/{comp_id}/excluir")
def propria_excluir(comp_id: int, con=Depends(get_con)):
    with con:
        con.execute("DELETE FROM comp_propria WHERE id=?", (comp_id,))
    return RedirectResponse(f"{PREFIXO}/proprias", status_code=303)
