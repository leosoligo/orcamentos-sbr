"""Regras da cesta/orçamento, compartilhadas pelo site (app/usuario.py) e pelo MCP."""
import io
import json
import re
import unicodedata
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from app.web import fmt_ref


def localizar(con, base, codigo):
    """Composição ou insumo (base + código) na referência mais recente que o contém.
    Retorna (tipo 'C'|'I', linha) ou (None, None)."""
    base = base.strip().upper()
    if base in ("PROPRIA", "PRÓPRIA"):
        from app import proprias
        row = proprias.para_orcamento(con, codigo)
        return ("C", row) if row else (None, None)
    for tipo, tabela, preco in (("C", "composicao", "custo"), ("I", "insumo", "preco")):
        row = con.execute(
            f"""SELECT t.*, t.{preco} AS preco_ref, r.base, r.uf, r.regiao, r.mes_ano, r.desonerado
                FROM {tabela} t JOIN referencia r ON r.id=t.ref_id
                WHERE r.base=? AND t.codigo=? ORDER BY r.mes_ano DESC LIMIT 1""", (base, codigo.strip().upper())).fetchone()
        if row:
            return tipo, row
    return None, None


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


def gerar_excel(con, cesta_id):
    """Retorna (bytes do .xlsx, nome do arquivo)."""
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
    refs = sorted({i["referencia"] for i in itens if i["referencia"]})
    ws["A3"] = "Referências: " + "; ".join(refs)
    ws["G2"], ws["H2"] = "BDI", (cesta["bdi"] or 0) / 100
    ws["G2"].font = Font(bold=True)
    ws["H2"].number_format = "0.00%"

    cab = ["Item", "Base", "Código", "Descrição", "Unid.", "Quant.", "Preço unit.", "Preço unit. c/ BDI", "Total"]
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
            for col in range(1, 10):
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


def duplicar(con, cesta_id):
    """Cópia do orçamento e dos itens; retorna o id novo."""
    c = con.execute("SELECT * FROM cesta WHERE id=?", (cesta_id,)).fetchone()
    if not c:
        raise KeyError(cesta_id)
    cur = con.execute("INSERT INTO cesta (nome, bdi, os, obs, status) VALUES (?,?,?,?,?)",
                      (f"{c['nome']} (cópia)", c["bdi"], c["os"], c["obs"], STATUS[0]))
    novo = cur.lastrowid
    con.execute("""INSERT INTO cesta_item (cesta_id, ordem, base, tipo, codigo, descricao, unidade, preco, quantidade,
                                          referencia, extra, nivel)
                   SELECT ?, ordem, base, tipo, codigo, descricao, unidade, preco, quantidade, referencia, extra, nivel
                   FROM cesta_item WHERE cesta_id=?""", (novo, cesta_id))
    return novo
