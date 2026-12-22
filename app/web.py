"""Infraestrutura compartilhada pelas rotas: conexão, templates e filtros."""
import json
import os
from pathlib import Path

from fastapi.templating import Jinja2Templates

from app import db

BASE_DIR = Path(__file__).parent
PREFIXO = "/ConsultaReferencias"  # caminho público (Tailscale Funnel) e local
SOURCE_DIR = Path(os.environ.get("CONSULTAREF_SOURCE", BASE_DIR.parent / "Source"))
templates = Jinja2Templates(directory=BASE_DIR / "templates")


def get_con():
    con = db.connect(check_same_thread=False)
    try:
        yield con
    finally:
        con.close()


# ---------------------------------------------------------------- filtros Jinja
def fmt_num(v, casas=2):
    if v is None or v == "":
        return ""
    s = f"{v:,.{casas}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def fmt_coef(v):
    """Coeficiente com até 7 casas, sem zeros à direita."""
    if v is None:
        return ""
    s = f"{v:.7f}".rstrip("0").rstrip(".")
    return s.replace(".", ",")


def fmt_ref(r):
    mes = r["mes_ano"][5:] + "/" + r["mes_ano"][:4]
    regiao = r["regiao"] if r["base"] == "SETOP" else r["uf"]
    return f"{r['base']} {regiao.title() if r['base'] == 'SETOP' else regiao} {mes} {'Des.' if r['desonerado'] else 'Não des.'}"


def cesta_atual(request):
    """Orçamento escolhido neste dispositivo (só o cookie, sem palpite) para o seletor do topo."""
    from app import orcamento
    con = db.connect()
    try:
        c = obter_cesta_ativa(con, request, criar=False, palpite=False)
        if c:
            itens = con.execute("SELECT preco, quantidade FROM cesta_item WHERE cesta_id=? AND nivel='item'", (c["id"],)).fetchall()
            c["total"] = orcamento.totais(c["bdi"], itens)[2]
        return c
    finally:
        con.close()


def obter_cesta_ativa(con, request, criar=True, palpite=True):
    cid = request.cookies.get("cesta_id", "")
    row = None
    if cid.isdigit():
        row = con.execute("SELECT * FROM cesta WHERE id=?", (int(cid),)).fetchone()
    if not row and not palpite:
        return None
    if not row:
        row = con.execute("SELECT * FROM cesta ORDER BY atualizado_em DESC LIMIT 1").fetchone()
    if not row and criar:
        from app import orcamento
        with con:
            novo = orcamento.criar(con, "Orçamento 1")
        row = con.execute("SELECT * FROM cesta WHERE id=?", (novo,)).fetchone()
    if not row:
        return None
    n = con.execute("SELECT count(*) FROM cesta_item WHERE cesta_id=? AND nivel='item'", (row["id"],)).fetchone()[0]
    return dict(row, n=n)


def fmt_datahora(s):
    """'2026-11-27 13:40:00' -> '27/11/2026 13:40'"""
    if not s or len(s) < 16:
        return s or ""
    return f"{s[8:10]}/{s[5:7]}/{s[:4]} {s[11:16]}"


templates.env.filters.update(datahora=fmt_datahora, num=fmt_num, coef=fmt_coef, ref=fmt_ref,
                             jsonload=lambda s: json.loads(s) if s else {})
def lista_cestas():
    con = db.connect()
    try:
        return con.execute("""SELECT c.id, c.nome, (SELECT count(*) FROM cesta_item i WHERE i.cesta_id=c.id AND i.nivel='item') n
                              FROM cesta c ORDER BY c.atualizado_em DESC""").fetchall()
    finally:
        con.close()


def opcoes_sinapi():
    from app import refs
    con = db.connect()
    try:
        return refs.opcoes(con)
    finally:
        con.close()


def chave_ref(r):
    from app import refs
    return refs.chave(r) if r else ""


templates.env.globals.update(cesta_atual=cesta_atual, lista_cestas=lista_cestas, opcoes_sinapi=opcoes_sinapi,
                             chave_ref=chave_ref, B=PREFIXO)
