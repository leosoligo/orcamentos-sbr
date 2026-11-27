"""Regras da cesta/orçamento, compartilhadas pelo site (app/usuario.py) e pelo MCP."""
import io
import re
import unicodedata
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from app.web import fmt_ref


def localizar(con, base, codigo):
    """Composição ou insumo (base + código) na referência mais recente que o contém.
    Retorna (tipo 'C'|'I', linha) ou (None, None)."""
    base = base.upper()
    for tipo, tabela, preco in (("C", "composicao", "custo"), ("I", "insumo", "preco")):
        row = con.execute(
            f"""SELECT t.*, t.{preco} AS preco_ref, r.base, r.uf, r.regiao, r.mes_ano, r.desonerado
                FROM {tabela} t JOIN referencia r ON r.id=t.ref_id
                WHERE r.base=? AND t.codigo=? ORDER BY r.mes_ano DESC LIMIT 1""", (base, codigo.strip().upper())).fetchone()
        if row:
            return tipo, row
    return None, None


def adicionar(con, cesta_id, tipo, row, quantidade=1.0, preco=None):
    """Insere um item na cesta com o preço da referência (ou `preco`, se informado)."""
    ordem = con.execute("SELECT coalesce(max(ordem),0)+1 FROM cesta_item WHERE cesta_id=?", (cesta_id,)).fetchone()[0]
    cur = con.execute(
        """INSERT INTO cesta_item (cesta_id, ordem, base, tipo, codigo, descricao, unidade, preco, quantidade, referencia)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (cesta_id, ordem, row["base"], tipo, row["codigo"], row["descricao"], row["unidade"],
         row["preco_ref"] if preco is None else preco, quantidade, fmt_ref(row)))
    tocar(con, cesta_id)
    return cur.lastrowid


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
    for k, it in enumerate(itens, 1):
        r = lin0 + k
        valores = [k, it["base"], it["codigo"], it["descricao"], it["unidade"], it["quantidade"], it["preco"],
                   f"=ROUND(G{r}*(1+$H$2),2)", f"=ROUND(F{r}*H{r},2)"]
        for col, v in enumerate(valores, 1):
            c = ws.cell(r, col, v)
            c.border = borda
            c.alignment = Alignment(vertical="top", wrap_text=(col == 4))
        ws.cell(r, 6).number_format = qtd
        for col in (7, 8, 9):
            ws.cell(r, col).number_format = moeda
    rt = lin0 + len(itens) + 1
    ws.cell(rt, 8, "TOTAL").font = Font(bold=True)
    tot = ws.cell(rt, 9, f"=SUM(I{lin0 + 1}:I{rt - 1})" if itens else 0)
    tot.font, tot.number_format, tot.border = Font(bold=True), moeda, borda

    for col, larg in zip("ABCDEFGHI", (6, 9, 13, 70, 8, 11, 14, 14, 15)):
        ws.column_dimensions[col].width = larg
    ws.freeze_panes = ws.cell(lin0 + 1, 1)
    ws.print_title_rows = f"{lin0}:{lin0}"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True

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
        itens = con.execute("SELECT preco, quantidade FROM cesta_item WHERE cesta_id=?", (c["id"],)).fetchall()
        _, sem, com = totais(c["bdi"], itens)
        saida.append(dict(c, n=len(itens), total_sem=sem, total_com=com))
    return saida


def duplicar(con, cesta_id):
    """Cópia do orçamento e dos itens; retorna o id novo."""
    c = con.execute("SELECT * FROM cesta WHERE id=?", (cesta_id,)).fetchone()
    if not c:
        raise KeyError(cesta_id)
    cur = con.execute("INSERT INTO cesta (nome, bdi, cliente, obs, status) VALUES (?,?,?,?,?)",
                      (f"{c['nome']} (cópia)", c["bdi"], c["cliente"], c["obs"], STATUS[0]))
    novo = cur.lastrowid
    con.execute("""INSERT INTO cesta_item (cesta_id, ordem, base, tipo, codigo, descricao, unidade, preco, quantidade, referencia)
                   SELECT ?, ordem, base, tipo, codigo, descricao, unidade, preco, quantidade, referencia
                   FROM cesta_item WHERE cesta_id=?""", (novo, cesta_id))
    return novo
