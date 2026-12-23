"""Relatórios do orçamento. Cada um é uma tabela (colunas, linhas, total, notas) usada igual pela tela, pelo Excel e pelo MCP.

Os preços do orçamento são congelados e podem ser editados à mão. Por isso a soma dos insumos, obtida abrindo as
composições na referência de cada item, pode não fechar com o orçamento: a diferença é sempre mostrada numa linha própria.
"""
import json

from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from app import proprias, refs
from app.orcamento import estruturar
from app.web import fmt_num, fmt_ref


def _r2(v):
    return round(v + (1e-9 if v >= 0 else -1e-9), 2)


def _col(k, rot, fmt="txt", larg=12):
    return dict(k=k, rot=rot, fmt=fmt, larg=larg)


C_BASE, C_COD, C_DESC, C_UN = _col("base", "Base", larg=9), _col("codigo", "Código", larg=13), _col("descricao", "Descrição", larg=70), _col("unidade", "Un", larg=8)


class _Dados:
    """Orçamento com as composições abertas sob demanda."""

    def __init__(self, con, cesta):
        self.con, self.cesta = con, cesta
        itens = con.execute("SELECT * FROM cesta_item WHERE cesta_id=? ORDER BY ordem", (cesta["id"],)).fetchall()
        self.linhas, self.sem, self.com = estruturar(cesta["bdi"], itens)
        self.itens = [l for l in self.linhas if l.get("nivel") != "titulo"]
        self.por_texto = {fmt_ref(r): r for r in con.execute("SELECT * FROM referencia")}
        self._filhos = {}

    def peso(self, v):
        return (v or 0) / self.com * 100 if self.com else 0.0

    def _comp(self, ref, codigo):
        return self.con.execute("SELECT * FROM composicao WHERE ref_id=? AND codigo=?", (ref["id"], codigo)).fetchone()

    def _classe(self, ref, codigo):
        r = self.con.execute("SELECT classe FROM insumo WHERE ref_id=? AND codigo=?", (ref["id"], codigo)).fetchone() if ref else None
        return (r["classe"] if r else "") or ""

    def abrir(self, ref, codigo):
        """Itens de 1 unidade da composição, com coeficiente por unidade; None se ela não publica itens ou depende de fórmula."""
        k = (ref["id"], codigo)
        if k not in self._filhos:
            comp = self._comp(ref, codigo)
            itens = refs.itens(self.con, comp, ref) if comp else []
            coefs, _ = proprias.coeficientes(ref["base"], comp, itens) if itens else (None, None)
            if not itens or coefs is None or comp["custo"] is None or any(i["preco_unit"] is None for i in itens):
                self._filhos[k] = None
            else:
                self._filhos[k] = [dict(
                    base=ref["base"], tipo="C" if i["tipo_item"] == "COMPOSICAO" else "I", codigo=i["codigo"], descricao=i["descricao"],
                    unidade=i["unidade"], coeficiente=c, preco=i["preco_unit"], preco_sp=i.get("preco_sp"), ref=ref,
                    total=i["custo"] if ref["base"] == "SINAPI" and i["custo"] is not None else c * i["preco_unit"])
                    for i, c in zip(itens, coefs)]
        return self._filhos[k]

    def filhos(self, it):
        """1º nível de um item do orçamento; None se ele não se abre."""
        if it["tipo"] != "C":
            return None
        if it["base"] != proprias.BASE:
            ref = self.por_texto.get(it["referencia"])
            return self.abrir(ref, it["codigo"]) if ref else None
        ex = json.loads(it["extra"]) if it["extra"] else {}
        candidatas = [self.por_texto[t] for t in ex.get("refs", []) if t in self.por_texto]
        saida = []
        for i in ex.get("itens", []):
            if i["preco"] is None:
                return None
            ref, tipo = None, i.get("tipo")
            # a referência em que o item custa o que foi congelado; as primeiras composições próprias não gravavam o tipo do item
            for r, t in ((r, t) for r in candidatas if r["base"] == i["base"] for t in ([tipo] if tipo else ["C", "I"])):
                tab, campo = ("composicao", "custo") if t == "C" else ("insumo", "preco")
                x = self.con.execute(f"SELECT {campo} v, descricao FROM {tab} WHERE ref_id=? AND codigo=?", (r["id"], i["codigo"])).fetchone()
                if x and x["v"] is not None and abs(x["v"] - i["preco"]) < .005 and (tipo or x["descricao"] == i["descricao"]):
                    ref, tipo = r, t
                    break
            saida.append(dict(i, ref=ref, tipo=tipo or "I", total=i["total"] if i["total"] is not None else i["coeficiente"] * i["preco"]))
        return saida or None

    def explodir(self):
        """Percorre todas as composições até os insumos. Retorna (insumos, composições, itens sem preço, itens com preço diferente do detalhado)."""
        insumos, comps, sem_preco, difer = {}, {}, [], []

        def somar(alvo, i, qtd, classe="", papel=""):
            k = (i["base"], i["tipo"], i["codigo"], round(i["preco"], 6), papel)
            l = alvo.setdefault(k, dict(base=i["base"], tipo=i["tipo"], codigo=i["codigo"], descricao=i["descricao"], unidade=i["unidade"],
                                        preco=i["preco"], quantidade=0.0, classe=classe, papel=papel))
            l["quantidade"] += qtd

        def descer(filhos, qtd, caminho):
            custo = 0.0
            for f in filhos:
                q = qtd * (f["coeficiente"] or 0)
                if not q:
                    continue
                if f["tipo"] == "C":
                    somar(comps, f, q, papel="Auxiliar")
                    netos = self.abrir(f["ref"], f["codigo"]) if f["ref"] and f["codigo"] not in caminho else None
                    if netos:
                        custo += descer(netos, q, caminho | {f["codigo"]})
                        continue
                somar(insumos, f, q, self._classe(f["ref"], f["codigo"]) if f["tipo"] == "I" else "COMPOSIÇÃO SEM DETALHAMENTO")
                custo += q * f["preco"]
            return custo

        for it in self.itens:
            if it["preco"] is None:
                sem_preco.append(it)
                continue
            q = it["quantidade"] or 0
            if not q:
                continue
            i = dict(it, ref=self.por_texto.get(it["referencia"]))
            if it["tipo"] == "C":
                somar(comps, i, q, papel="Serviço")
                filhos = self.filhos(it)
                if filhos:
                    unit = sum(f["total"] for f in filhos)
                    if abs(it["preco"] - unit) > .02:
                        difer.append(dict(it, detalhado=_r2(unit)))
                    descer(filhos, q, {it["codigo"]})
                    continue
            somar(insumos, i, q, self._classe(i["ref"], it["codigo"]) if it["tipo"] == "I" else "COMPOSIÇÃO SEM DETALHAMENTO")
        for d in (insumos, comps):
            for l in d.values():
                l["total"] = _r2(l["quantidade"] * l["preco"])
        return list(insumos.values()), list(comps.values()), sem_preco, difer


def _curva(linhas, base):
    """Ordena por valor e marca peso, acumulado e classe: A até 80%, B até 95%, C o restante."""
    linhas = sorted(linhas, key=lambda l: (-l["total"], l["codigo"]))
    ac = 0.0
    for n, l in enumerate(linhas, 1):
        classe = "A" if ac < 80 - 1e-9 else "B" if ac < 95 - 1e-9 else "C"
        l["peso"] = l["total"] / base * 100 if base else 0.0
        ac += l["peso"]
        l.update(pos=n, acumulado=ac, abc=classe)
    return linhas


def _notas_explosao(d, sem_preco, difer):
    n = ["Valores sem BDI. Cada composição foi aberta até os insumos com os preços da referência do item (mês e estado indicados no orçamento)."]
    if difer:
        n.append("Serviços com preço diferente do detalhamento (editado à mão): "
                 + "; ".join(f"{i['num']} {i['codigo']} (R$ {fmt_num(i['preco'])} no orçamento, R$ {fmt_num(i['detalhado'])} detalhado)" for i in difer) + ".")
    if sem_preco:
        n.append("Itens sem preço, fora da conta: " + "; ".join(f"{i['num']} {i['codigo']}" for i in sem_preco) + ".")
    return n


def _fecho(d, linhas, total):
    """Linha com o que falta para a soma dos insumos chegar ao total sem BDI do orçamento."""
    dif = _r2(d.sem - total)
    return [dict(descricao="Diferença para o orçamento (arredondamentos e preços editados)", total=dif, _estilo="dif")] if abs(dif) >= .01 else []


# ================================================================ relatórios
def resumo(d):
    linhas, solto = [], dict(num="", descricao="ITENS FORA DE MACROITEM", n=0, sem=0.0, com=0.0)
    for l in d.linhas:
        if l.get("nivel") == "titulo":
            linhas.append(dict(num=l["num"], descricao=l["descricao"], n=l["n"], sem=l["subtotal_sem"], com=l["subtotal_com"]))
        elif not l["titulo_id"]:
            solto["n"] += 1
            if l["total"] is not None:
                solto["com"] = _r2(solto["com"] + l["total"])
                solto["sem"] = _r2(solto["sem"] + _r2((l["quantidade"] or 0) * l["preco"]))
    if solto["n"]:
        linhas.insert(0, solto)
    for l in linhas:
        l.update(bdi=_r2(l["com"] - l["sem"]), peso=d.peso(l["com"]))
    return dict(colunas=[_col("num", "Item", larg=7), _col("descricao", "Etapa", larg=60), _col("n", "Itens", "int", 8), _col("sem", "Sem BDI", "num", 16),
                         _col("bdi", "BDI", "num", 14), _col("com", "Total com BDI", "num", 16), _col("peso", "Peso", "pct", 10)],
                linhas=linhas, notas=[],
                total=dict(descricao="TOTAL", n=len(d.itens), sem=d.sem, bdi=_r2(d.com - d.sem), com=d.com, peso=100.0 if d.com else 0.0))


def analitico(d):
    linhas, abertos, notas = [], 0, []
    for l in d.linhas:
        if l.get("nivel") == "titulo":
            linhas.append(dict(num=l["num"], descricao=l["descricao"], total=l["subtotal_com"], _estilo="titulo"))
            continue
        linhas.append(dict(num=l["num"], base=l["base"], codigo=l["codigo"], descricao=l["descricao"], unidade=l["unidade"], custo=l["preco"],
                           quantidade=l["quantidade"], preco_bdi=l["preco_bdi"], total=l["total"], _estilo="servico"))
        filhos = d.filhos(l)
        for f in filhos or []:
            linhas.append(dict(base=f["base"], codigo=f["codigo"], descricao=f["descricao"] + (" (preço de São Paulo)" if f.get("preco_sp") else ""),
                               unidade=f["unidade"], coeficiente=f["coeficiente"], preco=f["preco"], custo=f["total"],
                               tipo="Composição" if f["tipo"] == "C" else "Insumo", _estilo="sub"))
        if filhos:
            abertos += 1
            dif = (l["preco"] - _r2(sum(f["total"] for f in filhos))) if l["preco"] is not None else 0
            if abs(dif) >= .005:
                linhas.append(dict(descricao="Diferença para o valor do orçamento (arredondamento ou preço editado)", custo=_r2(dif), _estilo="dif"))
        elif l["tipo"] == "C":
            linhas.append(dict(descricao="Composição sem itens publicados ou com custo por fórmula", _estilo="obs"))
    if d.itens:
        notas.append("O custo de cada item é por unidade do serviço. Na SETOP, equipamento e mão de obra estão divididos pela produção da equipe.")
    return dict(colunas=[_col("num", "Item", larg=7), C_BASE, C_COD, C_DESC, C_UN, _col("coeficiente", "Coef.", "coef", 12), _col("preco", "Preço unit.", "num", 13),
                         _col("custo", "Custo unit.", "num4", 13), _col("quantidade", "Quant.", "qtd", 11), _col("preco_bdi", "Unit. c/ BDI", "num", 13),
                         _col("total", "Total c/ BDI", "num", 15)],
                linhas=linhas, notas=notas, total=dict(descricao="TOTAL COM BDI", total=d.com))


def abc_servicos(d):
    juntos = {}
    for i in d.itens:
        if i["total"] is None:
            continue
        k = (i["base"], i["tipo"], i["codigo"], i["preco"])
        l = juntos.setdefault(k, dict(base=i["base"], codigo=i["codigo"], descricao=i["descricao"], unidade=i["unidade"], preco=i["preco_bdi"],
                                      quantidade=0.0, total=0.0))
        l["quantidade"] += i["quantidade"] or 0
        l["total"] = _r2(l["total"] + i["total"])
    sem = [i for i in d.itens if i["total"] is None]
    notas = ["Valores com BDI. O mesmo código com o mesmo preço aparece uma vez só, com as quantidades somadas."]
    if sem:
        notas.append("Itens sem preço, fora da curva: " + "; ".join(f"{i['num']} {i['codigo']}" for i in sem) + ".")
    return dict(colunas=[_col("pos", "Nº", "int", 6), C_BASE, C_COD, C_DESC, C_UN, _col("quantidade", "Quant.", "qtd", 12), _col("preco", "Unit. c/ BDI", "num", 13),
                         _col("total", "Total c/ BDI", "num", 15), _col("peso", "Peso", "pct", 9), _col("acumulado", "Acumulado", "pct", 11), _col("abc", "Classe", larg=8)],
                linhas=_curva(juntos.values(), d.com), notas=notas, total=dict(descricao="TOTAL COM BDI", total=d.com, peso=100.0 if d.com else 0.0))


_INSUMO = [C_BASE, C_COD, C_DESC, _col("classe", "Tipo", larg=24), C_UN, _col("quantidade", "Quant.", "qtd", 13), _col("preco", "Preço unit.", "num", 13),
           _col("total", "Total sem BDI", "num", 15)]


def abc_insumos(d):
    ins, _, sem, difer = d.explodir()
    soma = _r2(sum(l["total"] for l in ins))
    linhas = _curva(ins, soma)
    return dict(colunas=[_col("pos", "Nº", "int", 6), *_INSUMO, _col("peso", "Peso", "pct", 9), _col("acumulado", "Acumulado", "pct", 11), _col("abc", "Classe", larg=8)],
                linhas=linhas + _fecho(d, linhas, soma), total=dict(descricao="TOTAL SEM BDI", total=d.sem),
                notas=["Peso e acumulado calculados sobre a soma dos insumos.", *_notas_explosao(d, sem, difer)])


def insumos(d):
    ins, _, sem, difer = d.explodir()
    ins.sort(key=lambda l: (l["classe"] or "~", l["descricao"] or "", l["codigo"]))
    linhas, soma = [], _r2(sum(l["total"] for l in ins))
    for classe in dict.fromkeys(l["classe"] for l in ins):
        do_tipo = [l for l in ins if l["classe"] == classe]
        linhas.append(dict(descricao=classe or "SEM TIPO INFORMADO", total=_r2(sum(l["total"] for l in do_tipo)), _estilo="titulo"))
        linhas += do_tipo
    return dict(colunas=_INSUMO, linhas=linhas + _fecho(d, linhas, soma), notas=_notas_explosao(d, sem, difer),
                total=dict(descricao="TOTAL SEM BDI", total=d.sem))


def composicoes(d):
    _, comps, _, _ = d.explodir()
    linhas = []
    for papel, rot in (("Serviço", "SERVIÇOS DO ORÇAMENTO"), ("Auxiliar", "COMPOSIÇÕES AUXILIARES (já incluídas no custo dos serviços)")):
        grupo = sorted((l for l in comps if l["papel"] == papel), key=lambda l: (l["base"], l["descricao"] or ""))
        if grupo:
            linhas += [dict(descricao=rot, _estilo="titulo"), *grupo]
    return dict(colunas=[C_BASE, C_COD, C_DESC, C_UN, _col("quantidade", "Quant.", "qtd", 13), _col("preco", "Custo unit.", "num", 13), _col("total", "Total sem BDI", "num", 15)],
                linhas=linhas, total=None, notas=["Valores sem BDI. Insumos lançados direto no orçamento não entram nesta lista."])


RELATORIOS = {
    "resumo": ("Resumo por etapa", "Valor e peso de cada macroitem", resumo),
    "analitico": ("Orçamento analítico", "Cada serviço com seus insumos e composições", analitico),
    "abc_servicos": ("Curva ABC de serviços", "Os serviços que mais pesam no total", abc_servicos),
    "abc_insumos": ("Curva ABC de insumos", "Os materiais, mão de obra e equipamentos que mais pesam", abc_insumos),
    "insumos": ("Lista de insumos", "Quantidade total de cada insumo, por tipo", insumos),
    "composicoes": ("Lista de composições", "Serviços e composições auxiliares, com a quantidade total", composicoes),
}


def gerar(con, cesta, quais):
    """[relatório] na ordem pedida; ValueError se algum não existe."""
    d = _Dados(con, cesta)
    saida = []
    for r in quais:
        if r not in RELATORIOS:
            raise ValueError(f"Relatório “{r}” não existe. Opções: {', '.join(RELATORIOS)}.")
        titulo, desc, fn = RELATORIOS[r]
        saida.append(dict(fn(d), id=r, titulo=titulo, sobre=desc))
    return saida


# ================================================================ Excel
_FMT = {"num": "#,##0.00", "num4": "#,##0.00##", "qtd": "#,##0.00##", "coef": "0.0000###", "pct": "0.00%", "int": "0"}


def planilha(wb, rel, cesta, base):
    """Acrescenta o relatório como uma aba, com os valores calculados."""
    ws = wb.create_sheet(rel["titulo"][:31])
    azul, claro, cinza = (PatternFill("solid", fgColor=c) for c in ("1F4E79", "DDEBF7", "F2F2F2"))
    fino = Side(style="thin", color="BFBFBF")
    borda = Border(left=fino, right=fino, top=fino, bottom=fino)
    ws["A1"], ws["A2"] = rel["titulo"], f"{cesta['nome']}{' · OS ' + cesta['os'] if cesta['os'] else ''}"
    ws["A3"] = f"Data-base: {base} · BDI {fmt_num(cesta['bdi'])}%"
    ws["A1"].font = Font(size=14, bold=True)
    cols, r = rel["colunas"], 5
    for n, c in enumerate(cols, 1):
        cel = ws.cell(r, n, c["rot"])
        cel.font, cel.fill, cel.border = Font(bold=True, color="FFFFFF"), azul, borda
        cel.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.column_dimensions[cel.column_letter].width = c["larg"]
    for l in rel["linhas"] + ([dict(rel["total"], _estilo="total")] if rel["total"] else []):
        r += 1
        est = l.get("_estilo")
        for n, c in enumerate(cols, 1):
            v = l.get(c["k"])
            cel = ws.cell(r, n, v / 100 if c["fmt"] == "pct" and v is not None else v)
            cel.border = borda
            cel.alignment = Alignment(vertical="top", wrap_text=c["k"] == "descricao", indent=1 if est == "sub" and c["k"] == "descricao" else 0)
            if c["fmt"] in _FMT:
                cel.number_format = _FMT[c["fmt"]]
            if est in ("titulo", "total"):
                cel.font, cel.fill = Font(bold=True), claro
            elif est == "servico":
                cel.font, cel.fill = Font(bold=True), cinza
            elif est in ("dif", "obs"):
                cel.font = Font(italic=True)
    for n in rel["notas"]:
        r += 1
        ws.cell(r + 1, 1, n).font = Font(italic=True, size=9)
    ws.freeze_panes = "A6"
    ws.print_title_rows = "5:5"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
