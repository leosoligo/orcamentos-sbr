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


def fmt_qtd(v):
    """Quantidade com 2 a 4 casas (os insumos somados têm muitas)."""
    if v and abs(v) < .01:
        return fmt_num(v, 6).rstrip("0")
    s = fmt_num(v, 4)
    return s[:-2] if s.endswith("00") else s.rstrip("0") if s else s


def fmt_ref(r):
    mes = r["mes_ano"][5:] + "/" + r["mes_ano"][:4]
    regiao = r["regiao"] if r["base"] == "SETOP" else r["uf"]
    return f"{r['base']} {regiao.title() if r['base'] == 'SETOP' else regiao} {mes} {'Des.' if r['desonerado'] else 'Não des.'}"


def fmt_ref_mes(r):
    """Referência sem o regime de encargos, para onde os dois preços aparecem juntos: 'SINAPI MG 11/2026'."""
    return fmt_ref(dict(r, desonerado=1)).removesuffix(" Des.")


def fmt_datahora(s):
    """'2026-11-27 13:40:00' -> '27/11/2026 13:40'"""
    if not s or len(s) < 16:
        return s or ""
    return f"{s[8:10]}/{s[5:7]}/{s[:4]} {s[11:16]}"


templates.env.filters.update(datahora=fmt_datahora, num=fmt_num, coef=fmt_coef, qtd=fmt_qtd, ref=fmt_ref, refmes=fmt_ref_mes,
                             jsonload=lambda s: json.loads(s) if s else {})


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


def modulo(request):
    """Módulo do menu lateral a que a página pertence."""
    p = request.scope["path"]
    if p == "/" or p.startswith("/orcamento"):
        return "orcamentos"
    return "proprias" if p.startswith("/propria") else "referencias" if p.startswith("/importar") else "consulta"


templates.env.globals.update(modulo=modulo, opcoes_sinapi=opcoes_sinapi, chave_ref=chave_ref, B=PREFIXO)
