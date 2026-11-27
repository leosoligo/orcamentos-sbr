"""Busca full-text (FTS5) sobre insumos e composições."""
import html
import re
import unicodedata

from app.db import norm_busca

RE_CODIGO = re.compile(r"^(?:[A-Za-z]{2,6}-?\d+|\d{3,})$")
RE_PALAVRA = re.compile(r"\d+|[^\W\d_]+")


def _sem_acento(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()


def tokens(q: str) -> list[str]:
    return re.findall(r"[0-9a-z]+", _sem_acento(norm_busca(q)).lower())


def montar_match(q: str) -> str | None:
    """'alvenaria bloco 14x19' -> '"alvenaria"* "bloco"* "14" "x"* "19"'.
    Números usam igualdade ('25' não traz '250'), exceto quando o termo é único
    (permite digitar o início de um código: '8729' -> 87292...)."""
    tk = tokens(q)
    if not tk:
        return None
    if len(tk) == 1:
        return f'"{tk[0]}"*'
    return " ".join(f'"{t}"' if t.isdigit() else f'"{t}"*' for t in tk)


def marcar(texto: str, tk: list[str]) -> str:
    """Escapa o HTML e destaca as palavras que casaram com a busca."""
    texto = texto or ""
    if not tk:
        return html.escape(texto)
    out, pos = [], 0
    for m in RE_PALAVRA.finditer(texto):
        w = _sem_acento(m.group()).lower()
        hit = any(w == t if (t.isdigit() and len(tk) > 1) else w.startswith(t) for t in tk)
        out.append(html.escape(texto[pos:m.start()]))
        out.append(f"<mark>{html.escape(m.group())}</mark>" if hit else html.escape(m.group()))
        pos = m.end()
    out.append(html.escape(texto[pos:]))
    return "".join(out)


def referencias_ativas(con):
    """Mais recente de cada base/UF/região/desoneração."""
    return con.execute(
        """SELECT * FROM referencia r WHERE mes_ano = (
               SELECT max(mes_ano) FROM referencia x
               WHERE x.base=r.base AND x.uf=r.uf AND x.regiao=r.regiao AND x.desonerado=r.desonerado)
           ORDER BY base"""
    ).fetchall()


SQL_BASE = f"""
    FROM busca b
    JOIN referencia r ON r.id = b.ref_id
    LEFT JOIN composicao c ON b.tipo = 'C' AND c.id = b.item_id
    LEFT JOIN insumo i     ON b.tipo = 'I' AND i.id = b.item_id
"""


def buscar(con, q: str, ref_ids: list[int], tipo: str = "", unidade: str = "", classe: str = "",
           limite: int = 50, offset: int = 0):
    """Retorna (total, linhas). Busca por código exato/prefixo tem prioridade."""
    q = (q or "").strip()
    match = montar_match(q)
    if not match or not ref_ids:
        return 0, []

    where = [f"b.ref_id IN ({','.join('?' * len(ref_ids))})"]
    params: list = list(ref_ids)
    if tipo in ("C", "I"):
        where.append("b.tipo = ?")
        params.append(tipo)
    if unidade:
        where.append("upper(coalesce(c.unidade, i.unidade)) = upper(?)")
        params.append(unidade.strip())
    if classe:
        where.append("coalesce(c.classe, i.classe) = ?")
        params.append(classe)

    # Código digitado (ex.: 87292, ED-50701): casa exato no código primeiro
    codigo = q.upper().replace(" ", "") if RE_CODIGO.match(q.replace(" ", "")) else None
    if codigo and "-" not in codigo:
        codigo = re.sub(r"^([A-Z]+)(\d+)$", r"\1-\2", codigo)

    cond = f"busca MATCH ? AND {' AND '.join(where)}"
    total = con.execute(f"SELECT count(*) {SQL_BASE} WHERE {cond}", [match, *params]).fetchone()[0]
    candidatos = con.execute(
        f"""SELECT b.tipo, b.item_id, r.base, r.uf, r.regiao, r.mes_ano, r.desonerado,
                   coalesce(c.codigo, i.codigo) AS codigo,
                   coalesce(c.descricao, i.descricao) AS descricao,
                   coalesce(c.unidade, i.unidade) AS unidade,
                   coalesce(c.custo, i.preco) AS preco,
                   coalesce(c.classe, i.classe) AS classe,
                   c.tipo AS subclasse, c.extra AS extra,
                   bm25(busca, 10.0, 1.0) AS bm
            {SQL_BASE}
            WHERE {cond}
            ORDER BY bm LIMIT {MAX_CANDIDATOS}""",
        [match, *params],
    ).fetchall()
    tk = tokens(q)
    candidatos.sort(key=lambda r: _relevancia(r, tk, codigo))
    return total, candidatos[offset:offset + limite]


MAX_CANDIDATOS = 3000


def _relevancia(r, tk, codigo):
    """Chave de ordenação: código exato > prefixo de código > termos no início
    e em sequência na descrição > bm25."""
    cod = r["codigo"] or ""
    palavras = [_sem_acento(w).lower() for w in RE_PALAVRA.findall(r["descricao"] or "")]
    posicoes = []
    for t in tk:
        p = next((k for k, w in enumerate(palavras) if (w == t if t.isdigit() and len(tk) > 1 else w.startswith(t))), 60)
        posicoes.append(min(p, 60))
    em_ordem = all(a < b for a, b in zip(posicoes, posicoes[1:]))
    return (
        not (codigo and cod == codigo),
        not (codigo and cod.startswith(codigo)),
        sum(posicoes) + (0 if em_ordem else 10),
        r["bm"],
    )


def classes(con, ref_ids):
    if not ref_ids:
        return []
    ph = ",".join("?" * len(ref_ids))
    return con.execute(
        f"""SELECT r.base, x.classe, count(*) n FROM (
                SELECT ref_id, classe FROM composicao WHERE classe IS NOT NULL AND ref_id IN ({ph})
                UNION ALL
                SELECT ref_id, classe FROM insumo WHERE classe IS NOT NULL AND ref_id IN ({ph})) x
            JOIN referencia r ON r.id = x.ref_id
            GROUP BY r.base, x.classe ORDER BY r.base, x.classe""",
        [*ref_ids, *ref_ids],
    ).fetchall()
