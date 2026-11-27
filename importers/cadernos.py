"""Indexa os Cadernos Técnicos SINAPI (PDF): código da composição -> arquivo/página.

Uso:
    python -m importers.cadernos ["Source/Cadernos Técnicos"]

Cada caderno tem uma ficha por composição. Na ficha, o código da própria composição
é o primeiro código de composição da página (os seguintes são subcomposições).
"""
import re
import sys
import time
from pathlib import Path

import pymupdf

from app import db

PASTA_PADRAO = Path(__file__).resolve().parent.parent / "Source" / "Cadernos Técnicos"
RE_COD = re.compile(r"(?<![\d.,/])\d{4,6}(?![\d.,/])")


def importar(pasta=PASTA_PADRAO, con=None, log=print):
    pasta = Path(pasta)
    t0 = time.time()
    con = con or db.connect()
    db.init_db(con)
    codigos = {r[0] for r in con.execute(
        "SELECT DISTINCT c.codigo FROM composicao c JOIN referencia r ON r.id=c.ref_id WHERE r.base='SINAPI'")}
    if not codigos:
        raise RuntimeError("Importe o SINAPI antes de indexar os cadernos")

    linhas = set()
    pdfs = sorted(pasta.glob("*.pdf"))
    for n, pdf in enumerate(pdfs, 1):
        try:
            doc = pymupdf.open(pdf)
        except Exception as e:  # PDF corrompido não interrompe o restante
            log(f"  aviso: {pdf.name}: {e}")
            continue
        for pagina in doc:
            todos = RE_COD.findall(pagina.get_text())
            if not todos:
                continue
            # a ficha começa pelo código da composição, mesmo que ela não exista na base importada
            principal = todos[0]
            for cod in dict.fromkeys(c for c in todos if c in codigos):
                linhas.add((cod, pdf.name, pagina.number + 1, int(cod == principal)))
        doc.close()
        if n % 25 == 0:
            log(f"  {n}/{len(pdfs)} cadernos")

    with con:
        con.execute("DELETE FROM caderno_ref")
        con.executemany("INSERT OR REPLACE INTO caderno_ref VALUES (?,?,?,?)", linhas)
    n_cod = len({l[0] for l in linhas})
    n_fichas = len({l[0] for l in linhas if l[3]})
    log(f"Cadernos: {len(pdfs)} PDFs, {n_cod} composições citadas, {n_fichas} com ficha, em {time.time() - t0:.0f}s")
    return n_cod


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    importar(sys.argv[1] if len(sys.argv) > 1 else PASTA_PADRAO)
