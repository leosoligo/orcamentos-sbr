"""Servidor MCP: consulta SINAPI/SETOP e monta orçamentos (cestas) a partir de uma conversa no Claude.

Usa o mesmo banco do site; as cestas criadas aqui aparecem em http://localhost:8000/cesta.
Executar (stdio):  python app/mcp_server.py
"""
import functools
import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Annotated
from urllib.parse import quote

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))  # o Claude Desktop não define o diretório de trabalho

from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402
from mcp.types import ToolAnnotations  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

from app import db, orcamento, proprias, refs, search  # noqa: E402
from app.main import _cadernos  # noqa: E402
from app.web import fmt_ref  # noqa: E402

URL = os.environ.get("CONSULTAREF_URL", "http://localhost:8000/ConsultaReferencias").rstrip("/")
PASTA_ORCAMENTOS = RAIZ / "Orcamentos"
LEITURA = ToolAnnotations(read_only_hint=True, open_world_hint=False)
ESCRITA = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)

INSTRUCOES = """Consulta às bases de referência de custos de obras SINAPI (Caixa) e SETOP (Minas Gerais) importadas
pelo usuário, e montagem de orçamentos (cestas) com exportação para Excel.

Regras:
- Preços vêm SEMPRE das ferramentas; nunca estime ou invente preço, código ou coeficiente.
- Cite base, código, unidade e referência (mês/ano, desoneração) de cada item.
- Busque com termos curtos e técnicos (ex.: "alvenaria bloco ceramico 14", "chapisco", "pintura latex acrilica").
  Se vier vazio, tente sinônimos ou menos palavras. Um código (87292, ED-50701) também é aceito.
- Havendo mais de uma composição plausível (preparo manual x betoneira, espessuras, alturas), apresente as opções
  e pergunte, a menos que o usuário já tenha dado o critério.
- Confira a unidade da composição antes de calcular a quantidade (m2, m3, m, un, kg...).
- Antes de gravar na cesta, mostre a lista de itens com quantidades; depois de gravar, informe o link da cesta.
- Itens SETOP de transporte podem ter custo por fórmula da distância X (ex.: "3,06X + 3,06"): peça a distância,
  calcule e informe o preço no campo preco ao adicionar.
- Composições próprias (base PROPRIA, código PROP-001...) são montadas com insumos/composições SINAPI e SETOP e
  coeficientes. Crie com criar_composicao_propria só com códigos e coeficientes confirmados pelo usuário ou
  extraídos de composições oficiais (detalhar_composicao); nunca invente coeficiente. Para uma composição
  semelhante a uma oficial, use copiar_composicao_oficial e ajuste com editar_composicao_propria. Elas entram no orçamento
  com adicionar_itens (base "PROPRIA"); o preço e a analítica ficam congelados no orçamento ao adicionar.
- Mês e estado dos preços: cada cesta tem uma data-base SINAPI (estado, mês, desoneração) e adicionar_itens usa sempre
  os preços dela. Ao montar um orçamento, busque com cesta_id para ver os mesmos preços. Sem cesta nem referencia, vale a
  referência padrão (veja listar_referencias). Não troque de mês ou estado por conta própria: se um código não existe na
  data-base, avise o usuário.
- Para comparar com outro mês/estado use comparar_referencia (não altera nada). mudar_referencia só com pedido do usuário.
- Para organizar o orçamento em etapas (1 PINTURA › 1.1, 1.2...), crie macroitens com criar_macroitem e informe
  macroitem em cada item de adicionar_itens. A numeração é automática.
- Cesta com finalizada=true está bloqueada para edição: só o usuário reabre, pelo site. Não contorne com cópia sem ele pedir.
- Para curva ABC, resumo por etapa, analítico e listas de insumos ou composições, use relatorio.
"""

mcp = MCPServer(name="consulta-referencias", title="Consulta Referências SINAPI/SETOP", instructions=INSTRUCOES)


def _ferramenta(**opcoes):
    """mcp.tool que repassa nossas mensagens (ValueError e orçamento finalizado): o SDK esconde o texto de qualquer erro que não seja ToolError."""
    def decorar(fn):
        @functools.wraps(fn)
        def chamada(*a, **k):
            try:
                return fn(*a, **k)
            except ValueError as e:
                raise ToolError(str(e)) from e
            except sqlite3.IntegrityError as e:
                if "finalizado" not in str(e):
                    raise
                raise ToolError(str(e)) from e
        return mcp.tool(**opcoes)(chamada)
    return decorar


def _con():
    return db.connect()


def _ref_txt(row):
    return fmt_ref(row)


REF_DESC = 'Mês e estado do SINAPI, ex.: "MG 11/2026" ou "RR 11/2026 desonerado". Vazio = data-base da cesta ou referência padrão.'
Referencia = Annotated[str, Field(description=REF_DESC)]


def _ctx(con, referencia="", cesta=None):
    ctx = refs.contexto(con, cesta)
    if referencia:
        ctx["SINAPI"] = refs.interpretar(con, referencia, ctx["SINAPI"])
    return ctx


def _nao_achou(con, o_que, base, ctx):
    ref = ctx.get(base.strip().upper())
    return f"{o_que} não existe em {fmt_ref(ref) if ref else base}"


def _extra(row):
    return json.loads(row["extra"]) if row["extra"] else {}


# ================================================================ consulta
@_ferramenta(annotations=LEITURA)
def listar_referencias() -> list[dict]:
    """Lista as referências importadas (base, mês, estados, desoneração), quantas composições/insumos têm e qual é a padrão,
    usada quando não se informa cesta nem referencia."""
    con = _con()
    try:
        padrao = {b: refs.padrao(con, b) for b in refs.BASES}
        return [dict(base=r["base"], mes_ano=r["mes_ano"], estados=r["ufs"], localidade=None if r["nacional"] else r["regiao"],
                     desoneracao=["desonerado" if d else "não desonerado" for d in r["regimes"]],
                     composicoes=r["n_comp"], insumos=r["n_ins"],
                     padrao=fmt_ref(padrao[r["base"]]) if padrao[r["base"]]["catalogo_id"] == r["id"] else None)
                for r in refs.agrupadas(con)]
    finally:
        con.close()


@_ferramenta(annotations=LEITURA)
def buscar(texto: str, base: str = "", tipo: str = "", unidade: str = "", limite: int = 15,
           cesta_id: int | None = None, referencia: Referencia = "") -> dict:
    """Busca composições e insumos por descrição (palavras em qualquer ordem, sem acento) ou por código.

    Args:
        texto: termos ou código. Ex.: "concreto fck 25", "reboco argamassa", "87292", "ED-50701".
        base: "SINAPI", "SETOP", "PROPRIA" (composições próprias) ou vazio para todas.
        tipo: "composicao", "insumo" ou vazio para ambos.
        unidade: filtra pela unidade exata (ex.: "m2", "m3").
        limite: máximo de resultados (1 a 50).
        cesta_id: mostra os preços da data-base desta cesta (use ao montar um orçamento).
    """
    con = _con()
    try:
        ctx = _ctx(con, referencia, _cesta(con, cesta_id) if cesta_id else None)
        ref_ids = [r["id"] for b, r in ctx.items() if r and (not base or b == base.upper())]
        t = {"composicao": "C", "composição": "C", "insumo": "I"}.get(tipo.lower(), "")
        if base.upper() in ("PROPRIA", "PRÓPRIA"):
            total, linhas = 0, []
        else:
            total, linhas = search.buscar(con, texto, ref_ids, t, unidade, limite=max(1, min(limite, 50)))
        props = [] if (base and base.upper() not in ("PROPRIA", "PRÓPRIA")) or t == "I" else proprias.buscar(con, texto, ctx=ctx)
        props = [p for p in props if not unidade or p["unidade"].lower() == unidade.lower()]
        return dict(total=total + len(props), resultados=[dict(
            base=proprias.BASE, tipo="composicao", codigo=p["codigo"], descricao=p["descricao"], unidade=p["unidade"],
            preco=p["custo"] if not p["faltando"] else None, referencia="Composição própria, calculada em " + "; ".join(fmt_ref(r) for r in ctx.values() if r))
            for p in props] + [dict(
            base=r["base"], tipo="composicao" if r["tipo"] == "C" else "insumo", codigo=r["codigo"],
            descricao=r["descricao"], unidade=r["unidade"], preco=r["preco"],
            preco_formula=_extra(r).get("custo_formula"),
            classe=" › ".join(x for x in (r["classe"], r["subclasse"]) if x) or None,
            referencia=_ref_txt(r)) for r in linhas])
    finally:
        con.close()


@_ferramenta(annotations=LEITURA)
def detalhar_composicao(codigo: str, base: str = "SINAPI", referencia: Referencia = "") -> dict:
    """Composição analítica: custo unitário, divisão de custos, itens (insumos e subcomposições com coeficiente,
    preço e total), dados SETOP (produção da equipe, custo horário, fórmula) e caderno técnico SINAPI."""
    con = _con()
    try:
        ctx = _ctx(con, referencia)
        tipo, c = orcamento.localizar(con, base, codigo, ctx, None if base.upper().startswith("PR") else "C")
        if tipo != "C":
            return dict(erro=_nao_achou(con, f"Composição {codigo}", base, ctx))
        if c["base"] == proprias.BASE:
            return dict(erro="Use detalhar_composicao_propria para composições próprias.")
        itens = refs.itens(con, c, ctx[c["base"]])
        ex = _extra(c)
        modo, cads = _cadernos(con, c) if c["base"] == "SINAPI" else (None, [])
        return dict(
            base=c["base"], codigo=c["codigo"], descricao=c["descricao"], unidade=c["unidade"],
            custo_unitario=c["custo"], custo_formula=ex.get("custo_formula"), referencia=_ref_txt(c),
            classe=" › ".join(x for x in (c["classe"], c["tipo"]) if x) or None,
            custos=dict(mao_de_obra=c["custo_mo"], material=c["custo_mat"], equipamento=c["custo_equip"],
                        servicos_terceiros=c["custo_terc"], outros=c["custo_outros"]),
            setop=dict(producao_equipe=c["producao"] or ex.get("producao_formula"), custo_horario=c["custo_horario"],
                       fic=ex.get("fic"), fit=ex.get("fit")) if c["base"] == "SETOP" else None,
            itens=[dict(grupo=i["grupo"] or ("Composições auxiliares" if i["tipo_item"] == "COMPOSICAO" else "Insumos"),
                        tipo=i["tipo_item"].lower(), codigo=i["codigo"], descricao=i["descricao"], unidade=i["unidade"],
                        coeficiente=i["coeficiente"], preco_unitario=i["preco_unit"], total=i["custo"],
                        observacao="valores por hora (÷ produção da equipe)" if i["grupo"] in ("Equipamento", "Mão-de-Obra")
                        else "sem preço no estado: usado o de São Paulo, como no SINAPI" if i["preco_sp"] else None)
                   for i in itens],
            caderno_tecnico=dict(situacao=modo, links=[f"{URL}/caderno/{quote(k['arquivo'])}#page={k['pagina']}" for k in cads])
            if modo else None,
            link=f"{URL}/c/{c['id']}")
    finally:
        con.close()


@_ferramenta(annotations=LEITURA)
def detalhar_insumo(codigo: str, base: str = "SINAPI", referencia: Referencia = "") -> dict:
    """Insumo: preço, classe, família de insumos (SINAPI) e composições que o utilizam."""
    con = _con()
    try:
        ctx = _ctx(con, referencia)
        tipo, i = orcamento.localizar(con, base, codigo, ctx, "I")
        if tipo != "I":
            return dict(erro=_nao_achou(con, f"Insumo {codigo}", base, ctx))
        ref = ctx[i["base"]]
        usado = refs.usado_em(con, ref, i["codigo"], "INSUMO", limite=100000)
        campos = ("representado", "descricao", "unidade", "coeficiente", "categoria")
        familia = [{k: f[k] for k in campos} for f in refs.familia(con, ref, i["codigo"])]
        return dict(
            base=i["base"], codigo=i["codigo"], descricao=i["descricao"], unidade=i["unidade"], preco=i["preco"],
            classe=i["classe"], origem_preco=i["origem"], referencia=_ref_txt(i),
            familia=familia if len(familia) > 1 else [],
            usado_em_total=len(usado), usado_em=[{k: r[k] for k in ("codigo", "descricao", "unidade", "coeficiente")} for r in usado[:25]],
            link=f"{URL}/i/{i['id']}")
    finally:
        con.close()


# ================================================================ cestas
def _id_categoria(con, nome, criar):
    if not nome.strip():
        return None
    c = orcamento.categoria_por_nome(con, nome)
    if c:
        return c["id"]
    if criar:
        return orcamento.criar_categoria(con, nome)
    raise ValueError(f"A categoria “{nome}” não existe. Existentes: {', '.join(x['nome'] for x in orcamento.categorias(con)) or 'nenhuma'}. "
                     "Para criá-la, confirme com o usuário e use criar_categoria=true.")


def _nome_categoria(con, c):
    r = con.execute("SELECT nome FROM categoria WHERE id=?", (c["categoria_id"],)).fetchone()
    return r["nome"] if r else None


class ItemNovo(BaseModel):
    base: str = Field(description="SINAPI, SETOP ou PROPRIA (composição própria, código PROP-...)")
    codigo: str = Field(description="Código da composição ou do insumo")
    quantidade: float = Field(description="Quantidade na unidade do item")
    preco: float | None = Field(None, description="Só para itens sem preço fixo (fórmula SETOP) ou se o usuário pedir outro preço")
    macroitem: str | None = Field(None, description="Macroitem onde o item entra: número (\"2\") ou nome (\"PINTURA\"). Vazio = fim do orçamento")


def _data_base(con, c):
    return [fmt_ref(r) for r in refs.contexto(con, c).values() if r]


def _cesta(con, cesta_id):
    c = con.execute("SELECT * FROM cesta WHERE id=?", (cesta_id,)).fetchone()
    if not c:
        raise ValueError(f"Cesta {cesta_id} não existe. Use listar_cestas ou criar_cesta.")
    return c


@_ferramenta(annotations=LEITURA)
def listar_cestas() -> list[dict]:
    """Lista as cestas (orçamentos) existentes, com categoria, número de itens e total com BDI."""
    con = _con()
    try:
        out = []
        for c in con.execute("SELECT * FROM cesta ORDER BY atualizado_em DESC").fetchall():
            itens = con.execute("SELECT * FROM cesta_item WHERE cesta_id=? AND nivel='item'", (c["id"],)).fetchall()
            _, sem, com = orcamento.totais(c["bdi"], itens)
            out.append(dict(id=c["id"], nome=c["nome"], categoria=_nome_categoria(con, c), finalizada=bool(c["finalizado_em"]), bdi_percentual=c["bdi"], data_base=_data_base(con, c), itens=len(itens),
                            total_sem_bdi=sem, total_com_bdi=com, atualizado_em=c["atualizado_em"]))
        return out
    finally:
        con.close()


@_ferramenta(annotations=LEITURA)
def ver_cesta(cesta_id: int) -> dict:
    """Itens de uma cesta com quantidade, preço, preço com BDI e total (arredondamento igual ao Excel exportado)."""
    con = _con()
    try:
        c = _cesta(con, cesta_id)
        itens = con.execute("SELECT * FROM cesta_item WHERE cesta_id=? ORDER BY ordem", (cesta_id,)).fetchall()
        linhas, sem, com = orcamento.estruturar(c["bdi"], itens)
        return dict(id=c["id"], nome=c["nome"], categoria=_nome_categoria(con, c), finalizada=bool(c["finalizado_em"]), bdi_percentual=c["bdi"], data_base=_data_base(con, c),
                    total_sem_bdi=sem, total_com_bdi=com,
                    itens=[dict(item_id=l["id"], item=l["num"], macroitem=True, descricao=l["descricao"],
                                subtotal_sem_bdi=l["subtotal_sem"], subtotal_com_bdi=l["subtotal_com"])
                           if l.get("nivel") == "titulo" else
                           dict(item_id=l["id"], item=l["num"], base=l["base"], codigo=l["codigo"], descricao=l["descricao"],
                                unidade=l["unidade"], quantidade=l["quantidade"], preco=l["preco"],
                                preco_com_bdi=l["preco_bdi"], total=l["total"], referencia=l["referencia"])
                           for l in linhas],
                    link=f"{URL}/cesta?id={c['id']}")
    finally:
        con.close()


@_ferramenta(annotations=ESCRITA)
def criar_cesta(nome: str, bdi_percentual: float = 0, referencia: Referencia = "", categoria: str = "",
                criar_categoria: bool = False) -> dict:
    """Cria uma cesta (orçamento) vazia. bdi_percentual em % (ex.: 25 para 25%). A referencia vira a data-base dela.
    categoria: nome do grupo de orçamentos (ex.: "SMEC"); vazio = sem categoria."""
    con = _con()
    try:
        ref = _ctx(con, referencia)["SINAPI"]
        with con:
            cid = orcamento.criar(con, nome.strip() or "Orçamento", bdi=bdi_percentual, sinapi=refs.chave(ref) if ref else "",
                                  categoria_id=_id_categoria(con, categoria, criar_categoria))
        return dict(id=cid, nome=nome, categoria=categoria or None, bdi_percentual=bdi_percentual, data_base=_data_base(con, _cesta(con, cid)),
                    link=f"{URL}/cesta?id={cid}")
    finally:
        con.close()


@_ferramenta(annotations=ESCRITA)
def editar_cesta(cesta_id: int, nome: str | None = None, bdi_percentual: float | None = None,
                 categoria: str | None = None, criar_categoria: bool = False) -> dict:
    """Renomeia a cesta, altera o BDI (%) e/ou muda a categoria ("" = sem categoria)."""
    con = _con()
    try:
        _cesta(con, cesta_id)
        with con:
            if categoria is not None:
                con.execute("UPDATE cesta SET categoria_id=? WHERE id=?", (_id_categoria(con, categoria, criar_categoria), cesta_id))
            if nome:
                con.execute("UPDATE cesta SET nome=? WHERE id=?", (nome.strip(), cesta_id))
            if bdi_percentual is not None:
                con.execute("UPDATE cesta SET bdi=? WHERE id=?", (bdi_percentual, cesta_id))
            orcamento.tocar(con, cesta_id)
    finally:
        con.close()
    return ver_cesta(cesta_id)


@_ferramenta(annotations=LEITURA)
def comparar_referencia(cesta_id: int, referencia: Referencia) -> dict:
    """Compara os preços da cesta com os de outro mês/estado do SINAPI, sem alterar nada. Itens sem preço na referência
    escolhida (ou com preço informado à mão) mantêm o atual nos dois totais; o motivo vem em cada item."""
    con = _con()
    try:
        c = _cesta(con, cesta_id)
        ctx = _ctx(con, referencia, c)
        r = orcamento.comparar(con, c, ctx)
        pct = lambda v: round(v, 2) if v is not None else None  # noqa: E731
        return dict(cesta=c["nome"], data_base_atual=_data_base(con, c), comparada_com=fmt_ref(ctx["SINAPI"]),
                    total_com_bdi_atual=r["com"], total_com_bdi_novo=r["com_novo"], diferenca_percentual=pct(r["dif"]),
                    itens_que_mantem_preco=r["mantidos"],
                    itens=[dict(item=l["num"], base=l["base"], codigo=l["codigo"], preco_atual=l["preco"],
                                preco_novo=l["preco_novo"] if l["situacao"] == "ok" else None, diferenca_percentual=pct(l["dif"]),
                                motivo=orcamento.MOTIVOS.get(l["situacao"])) for l in r["linhas"] if l.get("nivel") != "titulo"],
                    link=f"{URL}/orcamento/comparar?id={cesta_id}&ref={refs.chave(ctx['SINAPI'])}")
    finally:
        con.close()


@_ferramenta(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False))
def mudar_referencia(cesta_id: int, referencia: Referencia, atualizar_precos: bool = False, criar_copia: bool = True) -> dict:
    """Muda a data-base SINAPI de um orçamento. Só use a pedido do usuário. Por padrão cria uma cópia e preserva o original.
    atualizar_precos=False: os itens já lançados mantêm o preço e só os próximos usam a nova data-base.
    atualizar_precos=True: troca os preços dos itens (exceto os informados à mão ou sem preço na nova referência)."""
    con = _con()
    try:
        c = _cesta(con, cesta_id)
        ref = _ctx(con, referencia, c)["SINAPI"]
        with con:
            if criar_copia:
                cesta_id = orcamento.duplicar(con, cesta_id, f"{c['nome']} ({fmt_ref(ref)})")
            n = orcamento.mudar_referencia(con, cesta_id, refs.chave(ref), atualizar_precos)
    finally:
        con.close()
    return dict(precos_atualizados=n, copia_criada=criar_copia, cesta=ver_cesta(cesta_id))


@_ferramenta(annotations=ESCRITA)
def adicionar_itens(cesta_id: int, itens: list[ItemNovo]) -> dict:
    """Adiciona vários itens à cesta. O preço é o da data-base da cesta (não informe preco,
    exceto em itens com custo por fórmula ou quando o usuário pedir um preço diferente)."""
    con = _con()
    adicionados, erros = [], []
    try:
        ctx = _ctx(con, cesta=_cesta(con, cesta_id))
        with con:
            for it in itens:
                titulo_id = None
                if it.macroitem:
                    titulo_id = orcamento.titulo_por_ref(con, cesta_id, it.macroitem)
                    if not titulo_id:
                        erros.append(f"{it.base} {it.codigo}: macroitem \"{it.macroitem}\" não existe (crie com criar_macroitem)")
                        continue
                tipo, row = orcamento.localizar(con, it.base, it.codigo, ctx)
                if not tipo:
                    erros.append(_nao_achou(con, f"{it.base} {it.codigo}", it.base, ctx))
                    continue
                if row["preco_ref"] is None and it.preco is None:
                    erros.append(f"{it.base} {it.codigo}: sem preço fixo ({_extra(row).get('custo_formula') or 'sem custo'}); "
                                 "informe preco")
                    continue
                item_id = orcamento.adicionar(con, cesta_id, tipo, row, it.quantidade, it.preco, titulo_id=titulo_id)
                adicionados.append(dict(item_id=item_id, base=row["base"], codigo=row["codigo"], unidade=row["unidade"],
                                        quantidade=it.quantidade, preco=it.preco if it.preco is not None else row["preco_ref"],
                                        referencia=row["referencia"] if row["base"] == proprias.BASE else fmt_ref(row)))
    finally:
        con.close()
    return dict(adicionados=adicionados, erros=erros, cesta=ver_cesta(cesta_id))


@_ferramenta(annotations=ESCRITA)
def criar_macroitem(cesta_id: int, nome: str) -> dict:
    """Cria um macroitem (título de grupo, ex.: "PINTURA") no fim da cesta. A numeração (1, 1.1, 1.2...) é automática.
    Depois inclua os serviços nele com adicionar_itens informando macroitem."""
    con = _con()
    try:
        _cesta(con, cesta_id)
        with con:
            tid = orcamento.criar_titulo(con, cesta_id, nome)
        return dict(macroitem_id=tid, cesta=ver_cesta(cesta_id))
    finally:
        con.close()


@_ferramenta(annotations=ESCRITA)
def editar_item(item_id: int, quantidade: float | None = None, preco: float | None = None) -> dict:
    """Altera quantidade e/ou preço de um item da cesta (item_id vem de ver_cesta)."""
    con = _con()
    try:
        row = con.execute("SELECT cesta_id FROM cesta_item WHERE id=?", (item_id,)).fetchone()
        if not row:
            return dict(erro=f"Item {item_id} não existe")
        with con:
            if quantidade is not None:
                con.execute("UPDATE cesta_item SET quantidade=? WHERE id=?", (quantidade, item_id))
            if preco is not None:
                con.execute("UPDATE cesta_item SET preco=? WHERE id=?", (preco, item_id))
            orcamento.tocar(con, row["cesta_id"])
    finally:
        con.close()
    return ver_cesta(row["cesta_id"])


@_ferramenta(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False))
def remover_item(item_id: int) -> dict:
    """Remove um item da cesta (item_id vem de ver_cesta)."""
    con = _con()
    try:
        row = con.execute("SELECT cesta_id FROM cesta_item WHERE id=?", (item_id,)).fetchone()
        if not row:
            return dict(erro=f"Item {item_id} não existe")
        with con:
            con.execute("DELETE FROM cesta_item WHERE id=?", (item_id,))
            orcamento.tocar(con, row["cesta_id"])
    finally:
        con.close()
    return ver_cesta(row["cesta_id"])


@_ferramenta(annotations=LEITURA)
def relatorio(cesta_id: int, tipo: str) -> dict:
    """Relatório calculado da cesta. tipo: resumo (por etapa), analitico, abc_servicos, abc_insumos, insumos ou composicoes.
    Nos de insumos, a linha de diferença mostra o que não fecha com o orçamento (arredondamentos e preços editados): informe-a."""
    from app import relatorios
    con = _con()
    try:
        r = relatorios.gerar(con, _cesta(con, cesta_id), [tipo])[0]
        casas = lambda l: {k: round(v, 6) if isinstance(v, float) else v for k, v in l.items() if k != "_estilo" and v not in (None, "")}
        return dict(titulo=r["titulo"], linhas=[casas(l) for l in r["linhas"]], total=casas(r["total"]) if r["total"] else None, notas=r["notas"],
                    link=f"{URL}/orcamento/relatorio?id={cesta_id}&r={tipo}")
    finally:
        con.close()


@_ferramenta(annotations=ESCRITA)
def exportar_excel(cesta_id: int, relatorios: list[str] | None = None, coluna_peso: bool = False) -> dict:
    """Gera a planilha .xlsx da cesta (com fórmulas de BDI e totais) na pasta Orcamentos do projeto.
    relatorios: abas extras entre resumo, analitico, abc_servicos, abc_insumos, insumos, composicoes."""
    con = _con()
    try:
        _cesta(con, cesta_id)
        dados, nome = orcamento.gerar_excel(con, cesta_id, ["sintetico", *relatorios] if relatorios else None, coluna_peso)
    finally:
        con.close()
    PASTA_ORCAMENTOS.mkdir(exist_ok=True)
    caminho = PASTA_ORCAMENTOS / nome
    caminho.write_bytes(dados)
    return dict(arquivo=str(caminho), download=f"{URL}/cesta/{cesta_id}/excel")


# ================================================================ composições próprias
class ItemPropria(BaseModel):
    base: str = Field(description="SINAPI ou SETOP")
    codigo: str = Field(description="Código do insumo ou composição")
    coeficiente: float = Field(description="Quantidade do item por unidade da composição própria")


def _propria(con, codigo):
    c = proprias.obter(con, codigo=codigo)
    if not c:
        raise ValueError(f"Composição própria {codigo} não existe")
    return c


def _detalhe_propria(con, comp_id, ctx):
    r = proprias.resumo(con, comp_id, ctx)
    c = r["comp"]
    return dict(base=proprias.BASE, codigo=c["codigo"], descricao=c["descricao"], unidade=c["unidade"], obs=c["obs"],
                custo_unitario=r["custo"], itens_sem_preco=r["faltando"], referencias=r["refs"],
                itens=[dict(base=i["base"], tipo="composicao" if i["tipo"] == "C" else "insumo", codigo=i["codigo"],
                            descricao=i["descricao"], unidade=i["unidade"], coeficiente=i["coeficiente"],
                            preco_unitario=i["preco"], preco_de_sao_paulo=i["preco_sp"] or None, total=round(i["total"], 4) if i["total"] is not None else None)
                            for i in r["itens"]],
                link=f"{URL}/propria/{c['id']}")


@_ferramenta(annotations=LEITURA)
def listar_composicoes_proprias() -> list[dict]:
    """Lista as composições próprias salvas (código, descrição, unidade, custo atual, nº de itens)."""
    con = _con()
    try:
        return [dict(codigo=c["codigo"], descricao=c["descricao"], unidade=c["unidade"], custo_unitario=c["custo"],
                     itens=c["n"], itens_sem_preco=c["faltando"], link=f"{URL}/propria/{c['id']}")
                for c in proprias.listar(con)]
    finally:
        con.close()


@_ferramenta(annotations=LEITURA)
def detalhar_composicao_propria(codigo: str, referencia: Referencia = "") -> dict:
    """Analítica de uma composição própria (PROP-001...): itens com coeficiente, preço atual e total."""
    con = _con()
    try:
        return _detalhe_propria(con, _propria(con, codigo)["id"], _ctx(con, referencia))
    finally:
        con.close()


@_ferramenta(annotations=ESCRITA)
def criar_composicao_propria(descricao: str, unidade: str, itens: list[ItemPropria], obs: str = "",
                             referencia: Referencia = "") -> dict:
    """Cria e salva uma composição própria com insumos/composições SINAPI ou SETOP e seus coeficientes.
    Ex.: desobstrução de vaso = encanador 1,0 H + auxiliar de encanador 1,0 H por UN.
    Mostre os itens e coeficientes ao usuário antes de criar."""
    con = _con()
    try:
        ctx = _ctx(con, referencia)
        with con:
            cid, codigo, erros = proprias.criar(con, descricao, unidade, obs,
                                                [(i.base, i.codigo, i.coeficiente) for i in itens], ctx)
        return dict(criada=codigo, erros=erros, composicao=_detalhe_propria(con, cid, ctx))
    finally:
        con.close()


@_ferramenta(annotations=ESCRITA)
def copiar_composicao_oficial(codigo: str, base: str = "SINAPI", referencia: Referencia = "") -> dict:
    """Cria uma composição própria editável a partir de uma composição oficial SINAPI ou SETOP (mesmos itens e
    coeficientes). Use para montar composições semelhantes: copie e depois ajuste com editar_composicao_propria.
    SETOP: equipamento e mão de obra viram coeficiente por unidade (÷ produção da equipe), como na planilha oficial."""
    con = _con()
    try:
        ctx = _ctx(con, referencia)
        if base.strip().upper() not in refs.BASES:
            return dict(erro="Só composições SINAPI ou SETOP podem ser copiadas.")
        tipo, c = orcamento.localizar(con, base, codigo, ctx, "C")
        if tipo != "C":
            return dict(erro=_nao_achou(con, f"Composição {codigo}", base, ctx))
        with con:
            novo, erro = proprias.copiar_oficial(con, c["id"])
        if erro:
            return dict(erro=erro)
        d = _detalhe_propria(con, novo, ctx)
        return dict(criada=d["codigo"], custo_oficial=c["custo"], composicao=d)
    finally:
        con.close()


@_ferramenta(annotations=ESCRITA)
def editar_composicao_propria(codigo: str, descricao: str | None = None, unidade: str | None = None,
                              obs: str | None = None, itens: list[ItemPropria] | None = None,
                              referencia: Referencia = "") -> dict:
    """Altera uma composição própria. Se itens for informado, SUBSTITUI todos os itens pela nova lista.
    Orçamentos que já usam a composição não mudam (preço congelado)."""
    con = _con()
    try:
        c, ctx = _propria(con, codigo), _ctx(con, referencia)
        erros = []
        with con:
            proprias.editar(con, c["id"], descricao, unidade, obs)
            if itens is not None:
                erros = proprias.substituir_itens(con, c["id"], [(i.base, i.codigo, i.coeficiente) for i in itens], ctx)
        return dict(erros=erros, composicao=_detalhe_propria(con, c["id"], ctx))
    finally:
        con.close()


# ================================================================ prompt
@mcp.prompt(title="Montar orçamento")
def montar_orcamento(servico: str, bdi_percentual: str = "") -> str:
    """Roteiro para montar um orçamento a partir da descrição do serviço."""
    return f"""Monte um orçamento para: {servico}
{f"BDI: {bdi_percentual}%" if bdi_percentual else "Pergunte o BDI se não estiver claro (pode ser 0)."}

Passos:
1. Liste as etapas/serviços necessários e as quantidades (mostre o cálculo e as premissas).
2. Para cada serviço use `buscar` (prefira composições; confira a unidade) e, se houver dúvida, `detalhar_composicao`.
3. Apresente uma tabela: base, código, descrição resumida, unidade, quantidade, preço unitário, total.
   Pergunte quando houver mais de uma composição plausível.
4. Com a minha confirmação, `criar_cesta` + `adicionar_itens`, depois `exportar_excel`.
5. Informe o total sem e com BDI, o link da cesta e o arquivo Excel."""


if __name__ == "__main__":
    mcp.run("stdio")
