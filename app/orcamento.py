"""Regras da cesta/orçamento, compartilhadas pelo site (app/usuario.py) e pelo MCP."""
import io
import json
import re
import unicodedata
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from app import refs
from app.web import fmt_ref


def localizar(con, base, codigo, ctx, tipo=None):
    """Composição ou insumo (base + código) na referência do contexto `ctx` (refs.contexto).
    Retorna (tipo 'C'|'I', linha) ou (None, None) se não existe nela: nunca procura em outro mês ou estado."""
    base = base.strip().upper()
    if base in ("PROPRIA", "PRÓPRIA"):
        from app import proprias
        row = proprias.para_orcamento(con, codigo, ctx)
        return ("C", row) if row else (None, None)
    ref = ctx.get(base)
    if not ref:
        return None, None
    for t, tabela, preco in (("C", "composicao", "custo"), ("I", "insumo", "preco")):
        if tipo and t != tipo:
            continue
        row = con.execute(
            f"""SELECT t.*, t.{preco} AS preco_ref, r.base, r.uf, r.regiao, r.mes_ano, r.desonerado
                FROM {tabela} t JOIN referencia r ON r.id=t.ref_id
                WHERE t.ref_id=? AND t.codigo=?""", (ref["id"], codigo.strip().upper())).fetchone()
        if row:
            return t, row
    return None, None


# ---------------------------------------------------------------- categorias
def categorias(con):
    """Categorias em ordem alfabética, sem diferenciar acentos."""
    return sorted(con.execute("SELECT * FROM categoria").fetchall(),
                  key=lambda c: unicodedata.normalize("NFKD", c["nome"].lower()).encode("ascii", "ignore"))


def categoria_por_nome(con, nome):
    nome = " ".join((nome or "").split()).lower()
    return next((c for c in categorias(con) if c["nome"].lower() == nome), None)


def criar_categoria(con, nome):
    """Id da categoria com esse nome, criando se não existir."""
    nome = " ".join((nome or "").split())
    if not nome:
        raise ValueError("Informe o nome da categoria.")
    c = categoria_por_nome(con, nome)
    return c["id"] if c else con.execute("INSERT INTO categoria (nome) VALUES (?)", (nome,)).lastrowid


def renomear_categoria(con, cat_id, nome):
    nome = " ".join((nome or "").split())
    outra = categoria_por_nome(con, nome)
    if not nome or (outra and outra["id"] != cat_id):
        raise ValueError(f"Já existe a categoria “{outra['nome']}”." if outra else "Informe o nome da categoria.")
    con.execute("UPDATE categoria SET nome=? WHERE id=?", (nome, cat_id))


# ---------------------------------------------------------------- orçamento
def criar(con, nome, os="", bdi=0, sinapi="", categoria_id=None):
    """Orçamento novo. A data-base (SINAPI escolhido ou padrão; SETOP padrão) fica gravada nele."""
    ctx = refs.contexto(con, sinapi=sinapi)
    return con.execute("INSERT INTO cesta (nome, os, bdi, categoria_id, ref_sinapi, ref_setop) VALUES (?,?,?,?,?,?)",
                       (nome, os, bdi, categoria_id, *(refs.chave(ctx[b]) if ctx[b] else "" for b in refs.BASES))).lastrowid


def _reprecificar(con, it, ctx, por_texto):
    """Novo preço de um item no contexto. Retorna (situacao, linha nova|None):
    ok | manual (preço editado à mão) | ausente (código não existe) | sem_preco | unidade (mudou)."""
    if it["base"] == "PROPRIA":  # refaz a analítica congelada, sem puxar edições posteriores da composição
        ex = json.loads(it["extra"]) if it["extra"] else {}
        if it["preco"] is None or not ex.get("itens") or abs(it["preco"] - (ex.get("custo") or 0)) > .005:
            return "manual", None
        from app import proprias
        itens, custo, faltando, textos = proprias.precificar(con, ex["itens"], ctx)
        if faltando:
            return "sem_preco", None
        chaves = ("base", "tipo", "codigo", "descricao", "unidade", "coeficiente", "preco", "total")
        extra = dict(ex, custo=custo, refs=textos, itens=[{k: i.get(k) for k in chaves} for i in itens])
        return "ok", dict(preco_ref=custo, descricao=it["descricao"], referencia="Própria · " + "; ".join(textos),
                          extra=json.dumps(extra, ensure_ascii=False))
    origem = por_texto.get(it["referencia"])
    if not origem:
        return "manual", None  # sem a tabela de origem não dá para saber se o preço foi editado: preserva
    _, antes = localizar(con, it["base"], it["codigo"], {it["base"]: origem}, it["tipo"])
    if antes and (antes["preco_ref"] is None or it["preco"] is None or abs(antes["preco_ref"] - it["preco"]) > .005):
        return "manual", None
    _, novo = localizar(con, it["base"], it["codigo"], ctx, it["tipo"])
    if not novo:
        return "ausente", None
    if novo["preco_ref"] is None:
        return "sem_preco", None
    if (novo["unidade"] or "").upper() != (it["unidade"] or "").upper():
        return "unidade", None
    return "ok", dict(preco_ref=novo["preco_ref"], descricao=novo["descricao"], referencia=fmt_ref(novo), extra=it["extra"])


MOTIVOS = {"manual": "preço informado à mão ou de tabela não disponível", "ausente": "código não existe na referência escolhida",
           "sem_preco": "sem preço na referência escolhida", "unidade": "a unidade mudou na referência escolhida"}


def comparar(con, cesta, ctx):
    """Preços do orçamento hoje x preços no contexto `ctx`, sem gravar nada. Itens sem preço novo mantêm o atual nos dois totais."""
    itens = con.execute("SELECT * FROM cesta_item WHERE cesta_id=? ORDER BY ordem", (cesta["id"],)).fetchall()
    por_texto = {fmt_ref(r): r for r in con.execute("SELECT * FROM referencia")}
    linhas, sem, com = estruturar(cesta["bdi"], itens)
    novos, situacao = [], {}
    for it in itens:
        if it["nivel"] == "titulo":
            novos.append(dict(it))
            continue
        st, n = _reprecificar(con, it, ctx, por_texto)
        situacao[it["id"]] = (st, n)
        novos.append(dict(it, preco=n["preco_ref"]) if n else dict(it))
    depois, sem2, com2 = estruturar(cesta["bdi"], novos)
    saida = []
    for a, d in zip(linhas, depois):
        if a.get("nivel") == "titulo":
            saida.append(dict(a, subtotal_novo=d["subtotal_com"], dif=_dif(a["subtotal_com"], d["subtotal_com"])))
            continue
        st, n = situacao[a["id"]]
        saida.append(dict(a, situacao=st, novo=n, preco_novo=d["preco"], total_novo=d["total"], dif=_dif(a["preco"], d["preco"])))
    mantidos = [l for l in saida if l.get("situacao") not in (None, "ok")]
    return dict(linhas=saida, sem=sem, com=com, sem_novo=sem2, com_novo=com2, dif=_dif(com, com2), mantidos=len(mantidos),
                atualizados=sum(l.get("situacao") == "ok" for l in saida))


def _dif(a, b):
    return (b / a - 1) * 100 if a and b is not None else None


def mudar_referencia(con, cesta_id, sinapi, atualizar=False):
    """Troca o SINAPI da data-base do orçamento. Os itens só mudam de preço com atualizar=True (e os editados à mão, nunca)."""
    cesta = con.execute("SELECT * FROM cesta WHERE id=?", (cesta_id,)).fetchone()
    ref = refs.por_chave(con, sinapi)
    if not cesta or not ref or ref["base"] != "SINAPI":
        raise KeyError(cesta_id)
    n = 0
    if atualizar:
        for l in comparar(con, cesta, refs.contexto(con, cesta, sinapi))["linhas"]:
            if l.get("situacao") == "ok":
                con.execute("UPDATE cesta_item SET preco=?, descricao=?, referencia=?, extra=? WHERE id=?",
                            (l["novo"]["preco_ref"], l["novo"]["descricao"], l["novo"]["referencia"], l["novo"]["extra"], l["id"]))
                n += 1
    con.execute("UPDATE cesta SET ref_sinapi=? WHERE id=?", (sinapi, cesta_id))
    tocar(con, cesta_id)
    return n


def _ordem_no_fim(con, cesta_id, titulo_id=None):
    """Posição livre no fim do orçamento ou no fim do grupo do macroitem `titulo_id` (abre espaço deslocando os seguintes)."""
    fim = con.execute("SELECT coalesce(max(ordem),0)+1 FROM cesta_item WHERE cesta_id=?", (cesta_id,)).fetchone()[0]
    if not titulo_id:
        return fim
    t = con.execute("SELECT ordem FROM cesta_item WHERE id=? AND cesta_id=? AND nivel='titulo'", (titulo_id, cesta_id)).fetchone()
    if not t:
        return fim
    prox = con.execute("SELECT min(ordem) FROM cesta_item WHERE cesta_id=? AND nivel='titulo' AND ordem>?",
                       (cesta_id, t["ordem"])).fetchone()[0]
    if prox is None:
        return fim
    con.execute("UPDATE cesta_item SET ordem=ordem+1 WHERE cesta_id=? AND ordem>=?", (cesta_id, prox))
    return prox


def adicionar(con, cesta_id, tipo, row, quantidade=1.0, preco=None, titulo_id=None):
    """Insere um item na cesta com o preço da referência (ou `preco`, se informado).
    Com `titulo_id`, entra no fim daquele macroitem."""
    ordem = _ordem_no_fim(con, cesta_id, titulo_id)
    cur = con.execute(
        """INSERT INTO cesta_item (cesta_id, ordem, base, tipo, codigo, descricao, unidade, preco, quantidade, referencia, extra)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (cesta_id, ordem, row["base"], tipo, row["codigo"], row["descricao"], row["unidade"],
         row["preco_ref"] if preco is None else preco, quantidade,
         *((row["referencia"], row["extra"]) if row["base"] == "PROPRIA" else (fmt_ref(row), None))))
    tocar(con, cesta_id)
    return cur.lastrowid


def criar_titulo(con, cesta_id, nome):
    """Macroitem (título de grupo) no fim do orçamento."""
    ordem = _ordem_no_fim(con, cesta_id)
    cur = con.execute("""INSERT INTO cesta_item (cesta_id, ordem, base, tipo, codigo, descricao, nivel, quantidade)
                         VALUES (?,?,'','T','',?,'titulo',0)""", (cesta_id, ordem, (nome or "").strip().upper() or "MACROITEM"))
    tocar(con, cesta_id)
    return cur.lastrowid


def titulo_por_ref(con, cesta_id, ref):
    """Macroitem pelo número (\"2\") ou pelo nome (sem diferenciar maiúsculas). Retorna o id ou None."""
    ref = str(ref or "").strip()
    titulos = con.execute("SELECT id, descricao FROM cesta_item WHERE cesta_id=? AND nivel='titulo' ORDER BY ordem",
                          (cesta_id,)).fetchall()
    if ref.isdigit() and 1 <= int(ref) <= len(titulos):
        return titulos[int(ref) - 1]["id"]
    for t in titulos:
        if t["descricao"].strip().upper() == ref.upper():
            return t["id"]
    return None


def _blocos(itens):
    """Divide em blocos: [itens soltos antes do 1º macroitem] + [macroitem + seus itens]..."""
    blocos = []
    for it in itens:
        if it["nivel"] == "titulo" or not blocos:
            blocos.append([])
        blocos[-1].append(it)
    return blocos


def _regravar_ordem(con, ids):
    for k, i in enumerate(ids, 1):
        con.execute("UPDATE cesta_item SET ordem=? WHERE id=?", (k, i))


def mover(con, item_id, direcao):
    """Item: troca com o vizinho (pode mudar de grupo). Macroitem: move o grupo inteiro."""
    it = con.execute("SELECT * FROM cesta_item WHERE id=?", (item_id,)).fetchone()
    if not it:
        return False
    itens = con.execute("SELECT id, nivel FROM cesta_item WHERE cesta_id=? ORDER BY ordem", (it["cesta_id"],)).fetchall()
    ids = [r["id"] for r in itens]
    if it["nivel"] != "titulo":
        k = ids.index(item_id)
        j = k + (1 if direcao > 0 else -1)
        if 0 <= j < len(ids):
            ids[k], ids[j] = ids[j], ids[k]
    else:
        blocos = _blocos(itens)
        k = next(n for n, b in enumerate(blocos) if b[0]["id"] == item_id)
        j = k + (1 if direcao > 0 else -1)
        # não troca com o bloco de itens soltos do topo (eles passariam a pertencer a este macroitem)
        if 0 <= j < len(blocos) and blocos[j][0]["nivel"] == "titulo":
            blocos[k], blocos[j] = blocos[j], blocos[k]
        ids = [r["id"] for b in blocos for r in b]
    _regravar_ordem(con, ids)
    tocar(con, it["cesta_id"])
    return True


def remover(con, item_id, grupo=False):
    """Remove um item. Num macroitem, `grupo=True` remove também os itens dele; senão os itens sobem para o grupo anterior."""
    it = con.execute("SELECT * FROM cesta_item WHERE id=?", (item_id,)).fetchone()
    if not it:
        return
    if it["nivel"] == "titulo" and grupo:
        itens = con.execute("SELECT id, nivel FROM cesta_item WHERE cesta_id=? ORDER BY ordem", (it["cesta_id"],)).fetchall()
        bloco = next(b for b in _blocos(itens) if b[0]["id"] == item_id)
        con.executemany("DELETE FROM cesta_item WHERE id=?", [(r["id"],) for r in bloco])
    else:
        con.execute("DELETE FROM cesta_item WHERE id=?", (item_id,))
    tocar(con, it["cesta_id"])


def mover_para(con, cesta_id, ids, titulo_id=None):
    """Leva os itens `ids` (na ordem em que estão) para o fim do macroitem; sem `titulo_id`, para antes do 1º macroitem."""
    itens = con.execute("SELECT id, nivel FROM cesta_item WHERE cesta_id=? ORDER BY ordem", (cesta_id,)).fetchall()
    ids = set(ids)
    movidos = [i for i in itens if i["id"] in ids and i["nivel"] != "titulo"]
    fora = {i["id"] for i in movidos}
    blocos = _blocos([i for i in itens if i["id"] not in fora])
    if titulo_id:
        bloco = next((b for b in blocos if b[0]["id"] == titulo_id and b[0]["nivel"] == "titulo"), None)
        if bloco is None:
            raise KeyError(titulo_id)
        bloco += movidos
    elif blocos and blocos[0][0]["nivel"] != "titulo":
        blocos[0] += movidos
    else:
        blocos.insert(0, movidos)
    _regravar_ordem(con, [i["id"] for b in blocos for i in b])
    tocar(con, cesta_id)
    return len(movidos)


def importar_itens(con, destino_id, origem_id, ids, data_base=True, quantidades=True, macroitens=True, titulo_id=None):
    """Copia itens de outro orçamento. data_base=True: preços da data-base deste orçamento (os editados à mão, sem preço ou
    inexistentes nela mantêm o do outro). macroitens=True: entram no macroitem de mesmo nome, criado se preciso; senão, em `titulo_id` (None = sem macroitem).
    Retorna (quantos, [(descrição, motivo)] dos que mantiveram o preço)."""
    destino = con.execute("SELECT * FROM cesta WHERE id=?", (destino_id,)).fetchone()
    if not destino or destino_id == origem_id:
        raise KeyError(destino_id)
    ids, ctx = set(ids), refs.contexto(con, destino)
    por_texto = {fmt_ref(r): r for r in con.execute("SELECT * FROM referencia")}
    meus = {t["descricao"].strip().upper(): t["id"] for t in con.execute(
        "SELECT id, descricao FROM cesta_item WHERE cesta_id=? AND nivel='titulo' ORDER BY ordem DESC", (destino_id,))}
    grupo, n, mantidos, soltos = None, 0, [], []
    for it in con.execute("SELECT * FROM cesta_item WHERE cesta_id=? ORDER BY ordem", (origem_id,)).fetchall():
        if it["nivel"] == "titulo":
            grupo = it["descricao"].strip().upper()
            continue
        if it["id"] not in ids:
            continue
        st, novo = _reprecificar(con, it, ctx, por_texto) if data_base else ("ok", None)
        if st != "ok":
            mantidos.append((f"{it['codigo']} {it['descricao']}", MOTIVOS[st]))
        alvo = titulo_id
        if macroitens:
            alvo = (meus.get(grupo) or meus.setdefault(grupo, criar_titulo(con, destino_id, grupo))) if grupo else None
        ordem = _ordem_no_fim(con, destino_id, alvo)
        campos = dict(preco=novo["preco_ref"], descricao=novo["descricao"], referencia=novo["referencia"], extra=novo["extra"]) if novo else {
            k: it[k] for k in ("preco", "descricao", "referencia", "extra")}
        cur = con.execute("""INSERT INTO cesta_item (cesta_id, ordem, base, tipo, codigo, descricao, unidade, preco, quantidade, referencia, extra)
                             VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                          (destino_id, ordem, it["base"], it["tipo"], it["codigo"], campos["descricao"], it["unidade"], campos["preco"],
                           it["quantidade"] if quantidades else 1, campos["referencia"], campos["extra"]))
        n += 1
        if not alvo:
            soltos.append(cur.lastrowid)
    if soltos:
        mover_para(con, destino_id, soltos)
    tocar(con, destino_id)
    return n, mantidos


def remover_varios(con, cesta_id, ids):
    """Remove itens (nunca macroitens) deste orçamento."""
    n = sum(con.execute("DELETE FROM cesta_item WHERE id=? AND cesta_id=? AND nivel='item'", (i, cesta_id)).rowcount for i in set(ids))
    tocar(con, cesta_id)
    return n


def estruturar(bdi_pct, itens):
    """Linhas com numeração (1, 1.1, ...), preço c/ BDI, total e subtotal por macroitem. Retorna (linhas, sem, com)."""
    linhas, sem, com = totais(bdi_pct, [dict(i) for i in itens if (i["nivel"] if "nivel" in i.keys() else "item") != "titulo"])
    por_id = {l["id"]: l for l in linhas}
    saida, nt, ni, titulo = [], 0, 0, None
    for i in itens:
        i = dict(i)
        if i.get("nivel") == "titulo":
            nt, ni = nt + 1, 0
            titulo = dict(i, num=str(nt), subtotal_sem=0.0, subtotal_com=0.0, n=0)
            saida.append(titulo)
            continue
        ni += 1
        l = dict(por_id[i["id"]], num=f"{nt}.{ni}" if titulo else str(ni), titulo_id=titulo["id"] if titulo else None)
        if titulo:
            titulo["n"] += 1
            if l["total"] is not None:
                titulo["subtotal_com"] = round(titulo["subtotal_com"] + l["total"], 2)
                titulo["subtotal_sem"] = round(titulo["subtotal_sem"] + round((l["quantidade"] or 0) * l["preco"] + 1e-9, 2), 2)
        saida.append(l)
    return saida, sem, com


def tocar(con, cesta_id):
    con.execute("UPDATE cesta SET atualizado_em=datetime('now','localtime') WHERE id=?", (cesta_id,))


def totais(bdi_pct, itens):
    """Mesmo arredondamento da planilha: preço c/ BDI e total por item a 2 casas."""
    bdi = (bdi_pct or 0) / 100
    sem = com = 0.0
    linhas = []
    for it in itens:
        p, q = it["preco"], it["quantidade"] or 0
        p_bdi = round(p * (1 + bdi) + 1e-9, 2) if p is not None else None
        total = round(q * p_bdi + 1e-9, 2) if p_bdi is not None else None
        if p is not None:
            sem += round(q * p + 1e-9, 2)
            com += total
        linhas.append(dict(it, preco_bdi=p_bdi, total=total))
    return linhas, round(sem, 2), round(com, 2)


def gerar_excel(con, cesta_id, partes=None, peso=False):
    """Retorna (bytes do .xlsx, nome do arquivo). `partes`: 'sintetico' e/ou relatórios (relatorios.RELATORIOS), uma aba cada;
    vazio = só o sintético. `peso`: coluna com a participação de cada item no total."""
    cesta = con.execute("SELECT * FROM cesta WHERE id=?", (cesta_id,)).fetchone()
    if not cesta:
        raise KeyError(cesta_id)
    itens = con.execute("SELECT * FROM cesta_item WHERE cesta_id=? ORDER BY ordem", (cesta_id,)).fetchall()

    wb = Workbook()
    ws = wb.active
    ws.title = "Orçamento"
    azul = PatternFill("solid", fgColor="1F4E79")
    fino = Side(style="thin", color="BFBFBF")
    borda = Border(left=fino, right=fino, top=fino, bottom=fino)
    moeda, qtd = '#,##0.00', '#,##0.00##'

    ws["A1"] = cesta["nome"]
    ws["A1"].font = Font(size=14, bold=True)
    ws["A2"] = f"Gerado em {datetime.now():%d/%m/%Y %H:%M}"
    textos = sorted({i["referencia"] for i in itens if i["referencia"]})
    base = [fmt_ref(r) for r in refs.contexto(con, cesta).values() if r]
    ws["A2"] = f"{ws['A2'].value} · Data-base: {'; '.join(base)}"
    ws["A3"] = "Referências: " + "; ".join(textos)
    ws["G2"], ws["H2"] = "BDI", (cesta["bdi"] or 0) / 100
    ws["G2"].font = Font(bold=True)
    ws["H2"].number_format = "0.00%"

    cab = ["Item", "Base", "Código", "Descrição", "Unid.", "Quant.", "Preço unit.", "Preço unit. c/ BDI", "Total"] + (["Peso"] if peso else [])
    lin0 = 5
    for col, txt in enumerate(cab, 1):
        c = ws.cell(lin0, col, txt)
        c.font, c.fill, c.border = Font(bold=True, color="FFFFFF"), azul, borda
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    linhas, _, _ = estruturar(cesta["bdi"], itens)
    cinza = PatternFill("solid", fgColor="DDEBF7")
    titulo_lin = None  # (linha do macroitem, 1ª linha de item)

    def fechar(ate):
        if titulo_lin:
            r0, ini = titulo_lin
            c = ws.cell(r0, 9, f"=SUBTOTAL(9,I{ini}:I{ate})" if ate >= ini else 0)
            c.number_format, c.font = moeda, Font(bold=True)

    for k, it in enumerate(linhas, 1):
        r = lin0 + k
        if it.get("nivel") == "titulo":
            fechar(r - 1)
            titulo_lin = (r, r + 1)
            for col in range(1, len(cab) + 1):
                c = ws.cell(r, col)
                c.border, c.fill, c.font = borda, cinza, Font(bold=True)
            ws.cell(r, 1, it["num"]).alignment = Alignment(horizontal="left")
            ws.cell(r, 4, it["descricao"])
            continue
        valores = [it["num"], it["base"], it["codigo"], it["descricao"], it["unidade"], it["quantidade"], it["preco"],
                   f"=ROUND(G{r}*(1+$H$2),2)", f"=ROUND(F{r}*H{r},2)"]
        for col, v in enumerate(valores, 1):
            c = ws.cell(r, col, v)
            c.border = borda
            c.alignment = Alignment(vertical="top", wrap_text=(col == 4), horizontal="left" if col == 1 else None)
        ws.cell(r, 6).number_format = qtd
        for col in (7, 8, 9):
            ws.cell(r, col).number_format = moeda
    rt = lin0 + len(linhas) + 1
    fechar(rt - 1)
    ws.cell(rt, 8, "TOTAL").font = Font(bold=True)
    # SUBTOTAL ignora os subtotais dos macroitens: o total não conta em dobro
    tot = ws.cell(rt, 9, f"=SUBTOTAL(9,I{lin0 + 1}:I{rt - 1})" if linhas else 0)
    tot.font, tot.number_format, tot.border = Font(bold=True), moeda, borda

    if peso:
        for r in range(lin0 + 1, rt + 1):
            c = ws.cell(r, 10, f"=IF($I${rt}=0,0,I{r}/$I${rt})")
            c.number_format, c.border = "0.00%", borda
            c.font = Font(bold=ws.cell(r, 9).font.bold)
            c.alignment = Alignment(vertical="top")
        ws.column_dimensions["J"].width = 10

    for col, larg in zip("ABCDEFGHI", (6, 9, 13, 70, 8, 11, 14, 14, 15)):
        ws.column_dimensions[col].width = larg
    ws.freeze_panes = ws.cell(lin0 + 1, 1)
    ws.print_title_rows = f"{lin0}:{lin0}"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True

    # analítica congelada das composições próprias usadas no orçamento
    proprias = [it for it in itens if it["base"] == "PROPRIA" and it["extra"]]
    if proprias:
        wp = wb.create_sheet("Composições próprias")
        r = 1
        vistos = set()
        for it in proprias:
            if it["codigo"] in vistos:
                continue
            vistos.add(it["codigo"])
            ex = json.loads(it["extra"])
            wp.cell(r, 1, f"{it['codigo']} - {it['descricao']} ({it['unidade']})").font = Font(bold=True, size=12)
            r += 1
            for col, txt in enumerate(["Base", "Código", "Descrição", "Unid.", "Coeficiente", "Preço unit.", "Total"], 1):
                c = wp.cell(r, col, txt)
                c.font, c.fill, c.border = Font(bold=True, color="FFFFFF"), azul, borda
            r0 = r + 1
            for sub_it in ex.get("itens", []):
                r += 1
                vals = [sub_it["base"], sub_it["codigo"], sub_it["descricao"], sub_it["unidade"],
                        sub_it["coeficiente"], sub_it["preco"],
                        f"=E{r}*F{r}" if ex.get("arredonda") == "total" else f"=ROUND(E{r}*F{r},2)"]
                for col, v in enumerate(vals, 1):
                    c = wp.cell(r, col, v)
                    c.border = borda
                    c.alignment = Alignment(vertical="top", wrap_text=(col == 3))
                wp.cell(r, 5).number_format = '0.0000####'
                wp.cell(r, 6).number_format = moeda
                wp.cell(r, 7).number_format = '#,##0.0000' if ex.get("arredonda") == "total" else moeda
            r += 1
            wp.cell(r, 6, "Custo unit.").font = Font(bold=True)
            c = wp.cell(r, 7, f"=ROUND(SUM(G{r0}:G{r - 1}),2)")
            c.font, c.number_format, c.border = Font(bold=True), moeda, borda
            r += 1
            if ex.get("refs"):
                wp.cell(r, 1, "Referências: " + "; ".join(ex["refs"])).font = Font(italic=True, size=9)
            r += 2
        for col, larg in zip("ABCDEFG", (9, 13, 70, 8, 12, 14, 14)):
            wp.column_dimensions[col].width = larg
        wp.page_setup.orientation = "landscape"

    extras = [p for p in partes or [] if p != "sintetico"]
    if extras:
        from app import relatorios  # evita import circular
        for rel in relatorios.gerar(con, cesta, extras):
            relatorios.planilha(wb, rel, cesta, "; ".join(base))
        if "sintetico" not in partes:
            for aba in ("Orçamento", "Composições próprias"):
                if aba in wb.sheetnames:
                    del wb[aba]

    buf = io.BytesIO()
    wb.save(buf)
    nome = unicodedata.normalize("NFKD", cesta["nome"]).encode("ascii", "ignore").decode()
    nome = re.sub(r"[^\w\- ]", "", nome).strip() or "orcamento"
    return buf.getvalue(), f"{nome}.xlsx"


STATUS = ("Em elaboração", "Enviado", "Aprovado")


def listar(con):
    """Orçamentos (mais recentes primeiro) com nº de itens e totais."""
    saida = []
    for c in con.execute("SELECT * FROM cesta ORDER BY atualizado_em DESC, id DESC").fetchall():
        itens = con.execute("SELECT preco, quantidade FROM cesta_item WHERE cesta_id=? AND nivel='item'", (c["id"],)).fetchall()
        _, sem, com = totais(c["bdi"], itens)
        saida.append(dict(c, n=len(itens), total_sem=sem, total_com=com))
    return saida


def duplicar(con, cesta_id, nome=None):
    """Cópia do orçamento e dos itens; retorna o id novo."""
    c = con.execute("SELECT * FROM cesta WHERE id=?", (cesta_id,)).fetchone()
    if not c:
        raise KeyError(cesta_id)
    cur = con.execute("INSERT INTO cesta (nome, bdi, os, obs, status, ref_sinapi, ref_setop, categoria_id) VALUES (?,?,?,?,?,?,?,?)",
                      (nome or f"{c['nome']} (cópia)", c["bdi"], c["os"], c["obs"], STATUS[0], c["ref_sinapi"], c["ref_setop"], c["categoria_id"]))
    novo = cur.lastrowid
    con.execute("""INSERT INTO cesta_item (cesta_id, ordem, base, tipo, codigo, descricao, unidade, preco, quantidade,
                                          referencia, extra, nivel)
                   SELECT ?, ordem, base, tipo, codigo, descricao, unidade, preco, quantidade, referencia, extra, nivel
                   FROM cesta_item WHERE cesta_id=?""", (novo, cesta_id))
    return novo
