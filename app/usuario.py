"""Rotas do usuário: cesta/orçamento (+ Excel), favoritos, cadernos técnicos e importação."""
import io
import threading
from datetime import datetime
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse

from app import db, orcamento, proprias, refs, relatorios
from app.web import PREFIXO, SOURCE_DIR, fmt_ref, get_con, templates
from importers import cadernos as imp_cadernos
from importers import setop as imp_setop
from importers import sinapi as imp_sinapi
from importers import sinapi_nacional as imp_nacional

router = APIRouter()


def _item_cadastro(con, tipo, item_id):
    tabela, campo_preco = ("composicao", "custo") if tipo == "C" else ("insumo", "preco")
    row = con.execute(
        f"""SELECT t.codigo, t.descricao, t.unidade, t.{campo_preco} AS preco_ref, r.*
            FROM {tabela} t JOIN referencia r ON r.id=t.ref_id WHERE t.id=?""", (item_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Item não encontrado")
    return row


def _linha_na_data_base(con, cesta, tipo, item_id):
    """O item clicado, com o preço da data-base do orçamento (a tela pode estar mostrando outro mês/estado)."""
    ctx = refs.contexto(con, cesta)
    if tipo == "P":  # composição própria: preço e analítica congelados neste momento
        c = proprias.obter(con, item_id)
        if not c:
            raise HTTPException(404, "Composição própria não encontrada")
        return orcamento.localizar(con, proprias.BASE, c["codigo"], ctx)
    cad = _item_cadastro(con, tipo, item_id)
    t, it = orcamento.localizar(con, cad["base"], cad["codigo"], ctx, tipo)
    if not it:
        ref = ctx.get(cad["base"])
        raise HTTPException(422, f"{cad['codigo']} não existe em {fmt_ref(ref) if ref else cad['base']}, a data-base de "
                                 f"“{cesta['nome']}”. Mude a data-base do orçamento ou escolha outro código.")
    return t, it


# ================================================================ orçamentos
@router.get("/", response_class=HTMLResponse)
def lista_orcamentos(request: Request, con=Depends(get_con)):
    """Orçamentos em grupos por categoria; os sem categoria ficam por último."""
    cats = orcamento.categorias(con)
    grupos = {c["id"]: dict(id=c["id"], nome=c["nome"], lista=[]) for c in cats}
    grupos[None] = dict(id=None, nome="Sem categoria", lista=[])
    for o in orcamento.listar(con):
        grupos[o["categoria_id"]]["lista"].append(dict(o, data_base=refs.por_chave(con, o["ref_sinapi"])))
    if cats and not grupos[None]["lista"]:
        del grupos[None]
    for g in grupos.values():
        g["total"] = round(sum(o["total_com"] for o in g["lista"]), 2)
    return templates.TemplateResponse(request, "orcamentos.html", dict(
        grupos=list(grupos.values()), categorias=cats, vazio=not any(g["lista"] for g in grupos.values()),
        ref_padrao=refs.padrao(con, "SINAPI")))


@router.get("/cesta")
def cesta_antiga(id: int | None = None):
    return RedirectResponse(f"{PREFIXO}/orcamento?id={id}" if id else PREFIXO + "/", status_code=303)


@router.get("/orcamento", response_class=HTMLResponse)
def cesta_pagina(request: Request, id: int | None = None, con=Depends(get_con)):
    cesta = con.execute("SELECT * FROM cesta WHERE id=?", (id,)).fetchone() if id else None
    if not cesta:
        return RedirectResponse(PREFIXO + "/", status_code=303)
    itens = con.execute("SELECT * FROM cesta_item WHERE cesta_id=? ORDER BY ordem", (id,)).fetchall()
    linhas, _, _ = orcamento.estruturar(cesta["bdi"], itens)
    titulos = [l for l in linhas if l.get("nivel") == "titulo"]
    ctx = refs.contexto(con, cesta)
    return templates.TemplateResponse(request, "cesta.html", dict(
        cesta=dict(cesta), itens=linhas, titulos=titulos, ctx=ctx, dupla=refs.par(con, ctx["SINAPI"]),
        categorias=orcamento.categorias(con), status_lista=orcamento.STATUS,
        relatorios=relatorios.RELATORIOS, tem_outros=con.execute("SELECT count(*) FROM cesta").fetchone()[0] > 1))


@router.get("/orcamento/relatorio", response_class=HTMLResponse)
def orcamento_relatorio(request: Request, id: int, r: str = "resumo", con=Depends(get_con)):
    cesta = con.execute("SELECT * FROM cesta WHERE id=?", (id,)).fetchone()
    if not cesta or r not in relatorios.RELATORIOS:
        raise HTTPException(404)
    return templates.TemplateResponse(request, "relatorio.html", dict(
        cesta=cesta, rel=relatorios.gerar(con, cesta, [r])[0], relatorios=relatorios.RELATORIOS,
        bases=[x for x in refs.contexto(con, cesta).values() if x], hoje=datetime.now().strftime("%d/%m/%Y")))


@router.get("/orcamento/importar", response_class=HTMLResponse)
def orcamento_importar(request: Request, id: int, de: int | None = None, con=Depends(get_con)):
    """Escolha dos itens de outro orçamento para trazer para este."""
    cesta = con.execute("SELECT * FROM cesta WHERE id=?", (id,)).fetchone()
    if not cesta:
        raise HTTPException(404)
    if cesta["finalizado_em"]:
        return RedirectResponse(f"{PREFIXO}/orcamento?id={id}", status_code=303)
    origem = con.execute("SELECT * FROM cesta WHERE id=? AND id<>?", (de, id)).fetchone() if de else None
    linhas = orcamento.estruturar(origem["bdi"], con.execute(
        "SELECT * FROM cesta_item WHERE cesta_id=? ORDER BY ordem", (de,)).fetchall())[0] if origem else []
    titulos = [l for l in orcamento.estruturar(0, con.execute(
        "SELECT * FROM cesta_item WHERE cesta_id=? ORDER BY ordem", (id,)).fetchall())[0] if l.get("nivel") == "titulo"]
    return templates.TemplateResponse(request, "importar_itens.html", dict(
        cesta=cesta, origem=origem, itens=linhas, titulos=titulos, ctx=refs.contexto(con, cesta),
        outros=[o for o in orcamento.listar(con) if o["id"] != id and o["n"]]))


@router.post("/cesta/{cesta_id}/importar")
def cesta_importar(cesta_id: int, de: int = Form(...), itens: list[int] = Form([]), precos: str = Form("data_base"),
                   quantidades: str = Form(""), destino: str = Form("macroitens"), con=Depends(get_con)):
    if not itens:
        return RedirectResponse(f"{PREFIXO}/orcamento/importar?id={cesta_id}&de={de}", status_code=303)
    try:
        with con:
            n, mantidos = orcamento.importar_itens(con, cesta_id, de, itens, precos == "data_base", bool(quantidades),
                                                   destino == "macroitens", int(destino) if destino.isdigit() else None)
    except KeyError:
        raise HTTPException(404)
    return RedirectResponse(f"{PREFIXO}/orcamento?" + urlencode(dict(id=cesta_id, importados=n, mantidos=len(mantidos))), status_code=303)


@router.post("/cesta/{cesta_id}/finalizar")
def cesta_finalizar(cesta_id: int, reabrir: str = Form(""), con=Depends(get_con)):
    """Finalizado: itens, preços, BDI e dados ficam travados (ver as travas em db.py). Status e categoria continuam livres."""
    with con:
        con.execute("UPDATE cesta SET finalizado_em=" + ("NULL" if reabrir else "datetime('now','localtime')") + " WHERE id=?", (cesta_id,))
    return RedirectResponse(f"{PREFIXO}/orcamento?id={cesta_id}", status_code=303)


# ================================================================ categorias
@router.post("/categoria/nova")
def categoria_nova(nome: str = Form(""), con=Depends(get_con)):
    try:
        with con:
            cid = orcamento.criar_categoria(con, nome)
    except ValueError as e:
        raise HTTPException(422, str(e))
    return JSONResponse({"id": cid, "nome": con.execute("SELECT nome FROM categoria WHERE id=?", (cid,)).fetchone()["nome"]})


@router.post("/categoria/{cat_id}/renomear")
def categoria_renomear(cat_id: int, nome: str = Form(""), con=Depends(get_con)):
    try:
        with con:
            orcamento.renomear_categoria(con, cat_id, nome)
    except ValueError as e:
        raise HTTPException(422, str(e))
    return JSONResponse({"ok": True})


@router.post("/categoria/{cat_id}/excluir")
def categoria_excluir(cat_id: int, con=Depends(get_con)):
    """Os orçamentos dela ficam sem categoria; nenhum é apagado."""
    with con:
        con.execute("UPDATE cesta SET categoria_id=NULL WHERE categoria_id=?", (cat_id,))
        con.execute("DELETE FROM categoria WHERE id=?", (cat_id,))
    return JSONResponse({"ok": True})


# ================================================================ orçamento
@router.get("/orcamento/comparar", response_class=HTMLResponse)
def orcamento_comparar(request: Request, id: int, ref: str = "", con=Depends(get_con)):
    """Preços do orçamento hoje x em outro mês/estado do SINAPI (só leitura)."""
    cesta = con.execute("SELECT * FROM cesta WHERE id=?", (id,)).fetchone()
    if not cesta:
        raise HTTPException(404)
    atual = refs.contexto(con, cesta)["SINAPI"]
    ctx = refs.contexto(con, cesta, ref or (refs.chave(atual) if atual else refs.chave(refs.padrao(con, "SINAPI"))))
    return templates.TemplateResponse(request, "comparar.html", dict(
        cesta=cesta, atual=atual, nova=ctx["SINAPI"], c=orcamento.comparar(con, cesta, ctx), motivos=orcamento.MOTIVOS))


@router.post("/cesta/{cesta_id}/referencia")
def cesta_referencia(cesta_id: int, ref: str = Form(...), modo: str = Form(...), con=Depends(get_con)):
    """modo: copia (orçamento novo com os preços da referência) | atualizar (troca neste) | proximos (só itens novos)."""
    if modo not in ("copia", "atualizar", "proximos"):
        raise HTTPException(400)
    destino = cesta_id
    try:
        with con:
            if modo == "copia":
                c = con.execute("SELECT nome FROM cesta WHERE id=?", (cesta_id,)).fetchone()
                r = refs.por_chave(con, ref)
                if not c or not r:
                    raise KeyError(cesta_id)
                destino = orcamento.duplicar(con, cesta_id, f"{c['nome']} ({fmt_ref(r)})")
            orcamento.mudar_referencia(con, destino, ref, atualizar=modo != "proximos")
    except KeyError:
        raise HTTPException(404, "Orçamento ou referência não encontrados")
    return RedirectResponse(f"{PREFIXO}/orcamento?id={destino}", status_code=303)


@router.post("/cesta/nova")
def cesta_nova(nome: str = Form(""), os: str = Form(""), bdi: str = Form(""), ref: str = Form(""),
               categoria: str = Form(""), con=Depends(get_con)):
    n = con.execute("SELECT count(*) FROM cesta").fetchone()[0]
    with con:
        novo = orcamento.criar(con, nome.strip() or f"Orçamento {n + 1}", os.strip(), _num_form(bdi) or 0, ref,
                               _categoria(con, categoria))
    return RedirectResponse(f"{PREFIXO}/orcamento?id={novo}", status_code=303)


def _categoria(con, valor):
    """Id vindo do formulário; vazio ou inexistente = sem categoria."""
    c = con.execute("SELECT id FROM categoria WHERE id=?", (int(valor),)).fetchone() if valor.isdigit() else None
    return c["id"] if c else None


@router.post("/cesta/{cesta_id}/duplicar")
def cesta_duplicar(cesta_id: int, con=Depends(get_con)):
    try:
        with con:
            novo = orcamento.duplicar(con, cesta_id)
    except KeyError:
        raise HTTPException(404)
    return RedirectResponse(f"{PREFIXO}/orcamento?id={novo}", status_code=303)


@router.post("/cesta/{cesta_id}/editar")
def cesta_editar(cesta_id: int, nome: str = Form(None), bdi: str = Form(None), os: str = Form(None),
                 obs: str = Form(None), status: str = Form(None), categoria: str = Form(None), con=Depends(get_con)):
    with con:
        if categoria is not None:  # organizar não conta como alteração do orçamento
            con.execute("UPDATE cesta SET categoria_id=? WHERE id=?", (_categoria(con, categoria), cesta_id))
            return JSONResponse({"ok": True})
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
    return RedirectResponse(PREFIXO + "/", status_code=303)


@router.post("/cesta/{cesta_id}/incluir")
def cesta_incluir(cesta_id: int, tipo: str = Form(...), item_id: int = Form(...), titulo_id: int | None = Form(None),
                  con=Depends(get_con)):
    """Inclui pela busca da própria página do orçamento (neste orçamento, no macroitem escolhido)."""
    cesta = con.execute("SELECT * FROM cesta WHERE id=?", (cesta_id,)).fetchone()
    if not cesta:
        raise HTTPException(404)
    tipo, it = _linha_na_data_base(con, cesta, tipo, item_id)
    with con:
        novo = orcamento.adicionar(con, cesta_id, tipo, it, titulo_id=titulo_id)
    return JSONResponse(dict(item_id=novo, sem_preco=it["preco_ref"] is None))


@router.post("/cesta/{cesta_id}/itens/mover")
def cesta_itens_mover(cesta_id: int, ids: str = Form(...), titulo_id: str = Form(""), con=Depends(get_con)):
    try:
        with con:
            n = orcamento.mover_para(con, cesta_id, _ids(ids), int(titulo_id) if titulo_id.isdigit() else None)
    except KeyError:
        raise HTTPException(404, "Macroitem não encontrado")
    return JSONResponse({"n": n})


@router.post("/cesta/{cesta_id}/itens/remover")
def cesta_itens_remover(cesta_id: int, ids: str = Form(...), con=Depends(get_con)):
    with con:
        n = orcamento.remover_varios(con, cesta_id, _ids(ids))
    return JSONResponse({"n": n})


def _ids(s):
    return [int(i) for i in s.split(",") if i.strip().isdigit()]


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
def cesta_excel(cesta_id: int, partes: list[str] = Query([]), peso: str = "", con=Depends(get_con)):
    try:
        dados, nome = orcamento.gerar_excel(con, cesta_id, partes, bool(peso))
    except (KeyError, ValueError):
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
        nacional = imp_nacional.arquivo_referencia(p)
        if nacional:
            mes = imp_nacional.deduzir_mes(nacional)
            pastas.append(dict(nome=p.name, base="SINAPI", nacional=True,
                               info=f"{mes[5:]}/{mes[:4]} · 27 estados, com e sem desoneração"))
        elif any(p.glob("*Composicoes_Analitico*.xlsx")):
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
    lista = [dict(r, em_uso=refs.em_uso(con, r["id"])) for r in refs.agrupadas(con)]
    n_cad = con.execute("SELECT count(DISTINCT codigo) FROM caderno_ref").fetchone()[0]
    return templates.TemplateResponse(request, "importar.html", dict(
        refs=lista, padrao=refs.padrao(con, "SINAPI"), erro=request.query_params.get("erro"), pastas=_pastas_importaveis(), n_cad=n_cad, status=_status))


@router.post("/importar")
def importar(pasta: str = Form(...), uf: str = Form("")):
    if _status["rodando"]:
        raise HTTPException(409, "Já existe uma importação em andamento")
    alvo = next((p for p in _pastas_importaveis() if p["nome"] == pasta), None)
    if not alvo:
        raise HTTPException(400, "Pasta não reconhecida")
    caminho = SOURCE_DIR / alvo["nome"]
    if alvo.get("nacional"):
        threading.Thread(target=_rodar, args=(imp_nacional.importar, caminho), daemon=True).start()
    elif alvo["base"] == "SINAPI":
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
    """Exclui uma importação (no SINAPI nacional, o mês com todos os estados), se nada depende dela."""
    r = con.execute("SELECT catalogo_id FROM referencia WHERE id=?", (ref_id,)).fetchone()
    if not r:
        raise HTTPException(404)
    motivo = refs.em_uso(con, r["catalogo_id"])
    if motivo:
        return RedirectResponse(PREFIXO + "/importar?" + urlencode({"erro": f"Não foi excluída: {motivo}."}), status_code=303)
    with con:
        refs.excluir(con, r["catalogo_id"])
    return RedirectResponse(PREFIXO + "/importar", status_code=303)


@router.post("/referencia-padrao")
def referencia_padrao(ref: str = Form(...), con=Depends(get_con)):
    r = refs.por_chave(con, ref)
    if not r:
        raise HTTPException(404, "Referência não encontrada")
    with con:
        refs.definir_padrao(con, r)
    return RedirectResponse(PREFIXO + "/importar", status_code=303)


# ================================================================ composições próprias
@router.get("/proprias", response_class=HTMLResponse)
def proprias_lista(request: Request, con=Depends(get_con)):
    return templates.TemplateResponse(request, "proprias.html", dict(lista=proprias.listar(con), ref_padrao=refs.padrao(con, "SINAPI")))


@router.post("/propria/nova")
def propria_nova(descricao: str = Form(...), unidade: str = Form("UN"), con=Depends(get_con)):
    with con:
        cid, _, _ = proprias.criar(con, descricao, unidade)
    return RedirectResponse(f"{PREFIXO}/propria/{cid}", status_code=303)


@router.get("/propria/{comp_id}", response_class=HTMLResponse)
def propria_pagina(request: Request, comp_id: int, ref: str = "", con=Depends(get_con)):
    ctx = refs.contexto(con, sinapi=ref)
    r = proprias.resumo(con, comp_id, ctx)
    if not r:
        raise HTTPException(404, "Composição própria não encontrada")
    return templates.TemplateResponse(request, "propria.html", dict(r, ref_sinapi=ctx["SINAPI"], ref_padrao=refs.padrao(con, "SINAPI")))


@router.post("/propria/{comp_id}/editar")
def propria_editar(comp_id: int, descricao: str = Form(None), unidade: str = Form(None), obs: str = Form(None),
                   con=Depends(get_con)):
    with con:
        proprias.editar(con, comp_id, descricao, unidade, obs)
    return JSONResponse({"ok": True})


@router.post("/propria/{comp_id}/item")
def propria_item_novo(comp_id: int, base: str = Form(...), codigo: str = Form(...), coeficiente: str = Form("1"),
                      ref: str = Form(""), con=Depends(get_con)):
    with con:
        item_id, erro = proprias.adicionar_item(con, comp_id, base, codigo, _num_form(coeficiente) or 1,
                                                refs.contexto(con, sinapi=ref))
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
    r = con.execute("SELECT r.* FROM composicao c JOIN referencia r ON r.id=c.ref_id WHERE c.id=?", (composicao_id,)).fetchone()
    sufixo = "?" + urlencode({"ref": refs.chave(r)}) if r["base"] == "SINAPI" and refs.chave(r) != refs.chave(refs.padrao(con, "SINAPI")) else ""
    return RedirectResponse(f"{PREFIXO}/propria/{novo}{sufixo}", status_code=303)  # mostra o custo na mesma referência copiada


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
