"""Escolha da referência de preços (mês, estado, desoneração).

Cada referência tem uma chave natural ("SINAPI:MG:2024-01:0", "SETOP:CENTRAL:2024-01:0"), que não muda
quando a base é reimportada. Um contexto é o par {"SINAPI": referência, "SETOP": referência} usado para
precificar: o do orçamento (data-base dele) ou o padrão. Nada no app usa "a mais recente" por conta própria.

SINAPI nacional (planilha única com todos os estados): cada estado × desoneração é uma referência com seus
próprios insumos e composições (preços). Itens das composições, índice de busca e famílias são iguais em
todas e ficam guardados uma vez só, na referência dona do catálogo (referencia.catalogo_id).
"""
import json
import math
import re

BASES = ("SINAPI", "SETOP")
UFS = {"AC": "Acre", "AL": "Alagoas", "AM": "Amazonas", "AP": "Amapá", "BA": "Bahia", "CE": "Ceará",
       "DF": "Distrito Federal", "ES": "Espírito Santo", "GO": "Goiás", "MA": "Maranhão", "MG": "Minas Gerais",
       "MS": "Mato Grosso do Sul", "MT": "Mato Grosso", "PA": "Pará", "PB": "Paraíba", "PE": "Pernambuco",
       "PI": "Piauí", "PR": "Paraná", "RJ": "Rio de Janeiro", "RN": "Rio Grande do Norte", "RO": "Rondônia",
       "RR": "Roraima", "RS": "Rio Grande do Sul", "SC": "Santa Catarina", "SE": "Sergipe", "SP": "São Paulo",
       "TO": "Tocantins"}


def chave(r):
    return f"{r['base']}:{r['regiao'] if r['base'] == 'SETOP' else r['uf']}:{r['mes_ano']}:{int(r['desonerado'])}"


def por_chave(con, k):
    p = (k or "").split(":")
    if len(p) != 4 or p[3] not in ("0", "1"):
        return None
    campo = "regiao" if p[0] == "SETOP" else "uf"
    return con.execute(f"SELECT * FROM referencia WHERE base=? AND {campo}=? AND mes_ano=? AND desonerado=? "
                       "ORDER BY id DESC LIMIT 1", (p[0], p[1], p[2], int(p[3]))).fetchone()


# ---------------------------------------------------------------- padrão
def padrao(con, base):
    row = con.execute("SELECT valor FROM config WHERE chave=?", ("ref_" + base,)).fetchone()
    ref = por_chave(con, row["valor"]) if row else None
    return ref or con.execute("SELECT * FROM referencia WHERE base=? ORDER BY uf='MG' DESC, desonerado, mes_ano DESC LIMIT 1",
                              (base,)).fetchone()


def definir_padrao(con, ref):
    con.execute("INSERT OR REPLACE INTO config (chave, valor) VALUES (?,?)", ("ref_" + ref["base"], chave(ref)))


# ---------------------------------------------------------------- contexto
def contexto(con, cesta=None, sinapi=""):
    """Referências para precificar: a data-base do orçamento `cesta` (ou o padrão), com o SINAPI trocado por
    `sinapi` (chave) se informado. Referência gravada no orçamento que não existe mais fica None: sem preço,
    nunca o preço de outro mês."""
    ctx = {}
    for base in BASES:
        k = cesta["ref_" + base.lower()] if cesta else ""
        ctx[base] = por_chave(con, k) if k else padrao(con, base)
    if sinapi:
        ctx["SINAPI"] = por_chave(con, sinapi) or ctx["SINAPI"]
    return ctx


def interpretar(con, texto, atual=None):
    """'MG 11/2026', 'RR 11/2026 desonerado', 'SP' -> referência SINAPI (partes omitidas vêm de `atual`). ValueError se não existe."""
    t = (texto or "").upper()
    uf = next((p for p in re.findall(r"[A-Z]+", t) if p in UFS), atual["uf"] if atual else "MG")
    m = re.search(r"(\d{1,2})/(\d{4})", t) or re.search(r"(\d{4})-(\d{2})", t)
    if m:
        mes = f"{m[2]}-{int(m[1]):02d}" if "/" in m[0] else m[0]
    else:
        mes = atual["mes_ano"] if atual else ""
    if "DESONERAD" in t:
        des = 0 if re.search(r"(N[ÃA]O|SEM)\s+DESONERAD", t) else 1
    else:
        des = int(atual["desonerado"]) if atual else 0
    ref = por_chave(con, f"SINAPI:{uf}:{mes}:{des}")
    if not ref:
        raise ValueError(f"SINAPI {uf} {mes[5:]}/{mes[:4]} {'desonerado' if des else 'não desonerado'} não está importado "
                         "(veja listar_referencias)")
    return ref


def opcoes(con):
    """SINAPI para o seletor: [{valor: '2026-11', rotulo: '11/2026', ufs: {'MG': '01', ...}}], mais recente primeiro.
    ufs: regimes importados de cada estado (0 = não desonerado, 1 = desonerado)."""
    meses = {}
    for r in con.execute("SELECT DISTINCT uf, mes_ano, desonerado FROM referencia WHERE base='SINAPI' "
                         "ORDER BY mes_ano DESC, uf, desonerado"):
        m = meses.setdefault(r["mes_ano"], dict(valor=r["mes_ano"], rotulo=f"{r['mes_ano'][5:]}/{r['mes_ano'][:4]}", ufs={}))
        m["ufs"][r["uf"]] = m["ufs"].get(r["uf"], "") + str(int(r["desonerado"]))
    return list(meses.values())


def par(con, ref):
    """(não desonerado, desonerado) do mesmo mês e estado do SINAPI, ou None se só um dos dois está importado."""
    if not ref or ref["base"] != "SINAPI":
        return None
    dois = [por_chave(con, f"SINAPI:{ref['uf']}:{ref['mes_ano']}:{d}") for d in (0, 1)]
    return tuple(dois) if all(dois) else None


def para_consulta(con, ref):
    """Na Consulta os dois regimes aparecem juntos: a página parte sempre do não desonerado, se houver o par."""
    p = par(con, ref)
    return p[0] if p else ref


def precos(con, ref, tipo, codigos):
    """{codigo: preço} de composições (tipo C) ou insumos (I) na referência."""
    codigos, saida = list(codigos), {}
    tabela, campo = ("composicao", "custo") if tipo == "C" else ("insumo", "preco")
    for k in range(0, len(codigos), 500):
        parte = codigos[k:k + 500]
        saida.update((r[0], r[1]) for r in con.execute(
            f"SELECT codigo, {campo} FROM {tabela} WHERE ref_id=? AND codigo IN ({','.join('?' * len(parte))})", (ref["id"], *parte)))
    return saida


def agrupadas(con):
    """Uma linha por importação (o SINAPI nacional reúne os estados), para as telas e o MCP."""
    saida = []
    for r in con.execute("SELECT * FROM referencia WHERE catalogo_id=id ORDER BY base, mes_ano DESC").fetchall():
        filhas = con.execute("SELECT uf, desonerado FROM referencia WHERE catalogo_id=?", (r["id"],)).fetchall()
        n_c, n_i = (con.execute(f"SELECT count(*) FROM {t} WHERE ref_id=?", (r["id"],)).fetchone()[0]
                    for t in ("composicao", "insumo"))
        saida.append(dict(r, ufs=sorted({f["uf"] for f in filhas}), regimes=sorted({f["desonerado"] for f in filhas}),
                          n_comp=n_c, n_ins=n_i))
    return saida


def em_uso(con, catalogo_id):
    """Motivo para não excluir a importação (padrão ou data-base de orçamento), ou None."""
    chaves = {chave(r) for r in con.execute("SELECT * FROM referencia WHERE catalogo_id=?", (catalogo_id,))}
    for base in BASES:
        p = padrao(con, base)
        if p and chave(p) in chaves:
            return "é a referência padrão"
    for c in con.execute("SELECT nome, ref_sinapi, ref_setop FROM cesta"):
        if c["ref_sinapi"] in chaves or c["ref_setop"] in chaves:
            return f"é a data-base do orçamento “{c['nome']}”"
    return None


def excluir(con, catalogo_id):
    """Exclui a importação inteira (todos os estados do mês, no SINAPI nacional)."""
    con.execute("DELETE FROM busca WHERE ref_id=?", (catalogo_id,))
    con.execute("DELETE FROM referencia WHERE catalogo_id=? AND id<>?", (catalogo_id, catalogo_id))
    con.execute("DELETE FROM referencia WHERE id=?", (catalogo_id,))


# ---------------------------------------------------------------- itens das composições
def truncar(v):
    """Regra do SINAPI: o total de cada item é truncado (não arredondado) em 2 casas."""
    return math.floor(v * 100 + 1e-6) / 100


def ref_sp(con, ref):
    """São Paulo do mesmo mês/regime: no SINAPI nacional, supre o insumo sem preço no estado (a coluna %AS da planilha)."""
    if not ref or not ref["nacional"] or ref["uf"] == "SP":
        return None
    return con.execute("SELECT * FROM referencia WHERE catalogo_id=? AND uf='SP' AND desonerado=?",
                       (ref["catalogo_id"], ref["desonerado"])).fetchone()


def itens(con, comp, ref):
    """Itens da composição `comp` precificados na referência `ref`, com comp_id/insumo_id do cadastro.
    preco_sp=True: insumo sem preço no estado, usado o de São Paulo como faz o SINAPI."""
    linhas = con.execute(
        """SELECT i.*, c2.id AS comp_id, c2.custo AS custo_ref, n.id AS insumo_id, n.preco AS preco_ref, n.origem AS origem_ref
           FROM comp_item i
           LEFT JOIN composicao c2 ON i.tipo_item='COMPOSICAO' AND c2.ref_id=:ref AND c2.codigo=i.codigo
           LEFT JOIN insumo n      ON i.tipo_item='INSUMO'     AND n.ref_id=:ref  AND n.codigo=i.codigo
           WHERE i.composicao_id=(SELECT id FROM composicao WHERE ref_id=:cat AND codigo=:cod) ORDER BY i.ordem""",
        dict(ref=ref["id"], cat=ref["catalogo_id"], cod=comp["codigo"])).fetchall()
    saida = [dict(i, preco_sp=False) for i in linhas]
    if not ref["nacional"]:
        return saida
    sp = ref_sp(con, ref)
    for i in saida:
        p = i["custo_ref"] if i["tipo_item"] == "COMPOSICAO" else i["preco_ref"]
        i["origem"] = i["origem_ref"]
        if p is None and sp and i["insumo_id"]:
            p = con.execute("SELECT preco FROM insumo WHERE ref_id=? AND codigo=?", (sp["id"], i["codigo"])).fetchone()["preco"]
            i["preco_sp"] = p is not None
        i["preco_unit"] = p
        i["custo"] = truncar(p * i["coeficiente"]) if p is not None and i["coeficiente"] is not None else None
    return saida


def usado_em(con, ref, codigo, tipo_item, limite=300):
    """Composições que usam o código, com o custo na referência `ref`."""
    return con.execute(
        """SELECT p.id, p.codigo, p.descricao, p.unidade, p.custo, i.coeficiente
           FROM comp_item i JOIN composicao o ON o.id=i.composicao_id AND o.ref_id=?
           JOIN composicao p ON p.ref_id=? AND p.codigo=o.codigo
           WHERE i.codigo=? AND i.tipo_item=? ORDER BY p.codigo LIMIT ?""",
        (ref["catalogo_id"], ref["id"], codigo, tipo_item, limite)).fetchall()


def familia(con, ref, codigo):
    """Família do insumo com o preço na referência; o coeficiente de alguns insumos varia por estado."""
    linhas = con.execute(
        """SELECT f.*, n.id AS insumo_id, n.preco FROM familia_insumo f
           LEFT JOIN insumo n ON n.ref_id=:ref AND n.codigo=f.representado
           WHERE f.ref_id=:cat AND f.representativo = (
               SELECT representativo FROM familia_insumo WHERE ref_id=:cat AND representado=:cod LIMIT 1)
           ORDER BY f.categoria DESC, f.representado""",
        dict(ref=ref["id"], cat=ref["catalogo_id"], cod=codigo)).fetchall()
    return [dict(f, coeficiente=json.loads(f["coef_uf"]).get(ref["uf"]) if f["coef_uf"] else f["coeficiente"]) for f in linhas]
