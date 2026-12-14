"""Servidor MCP: consulta SINAPI/SETOP e monta orçamentos (cestas) a partir de uma conversa no Claude.

Usa o mesmo banco do site; as cestas criadas aqui aparecem em http://localhost:8000/cesta.
Executar (stdio):  python app/mcp_server.py
"""
import json
import os
import sys
from pathlib import Path
from urllib.parse import quote

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))  # o Claude Desktop não define o diretório de trabalho

from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.types import ToolAnnotations  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

from app import db, orcamento, proprias, search  # noqa: E402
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
- Para organizar o orçamento em etapas (1 PINTURA › 1.1, 1.2...), crie macroitens com criar_macroitem e informe
  macroitem em cada item de adicionar_itens. A numeração é automática.
"""

mcp = MCPServer(name="consulta-referencias", title="Consulta Referências SINAPI/SETOP", instructions=INSTRUCOES)


def _con():
    return db.connect()


def _ref_txt(row):
    return fmt_ref(row)


def _extra(row):
    return json.loads(row["extra"]) if row["extra"] else {}


# ================================================================ consulta
@mcp.tool(annotations=LEITURA)
def listar_referencias() -> list[dict]:
    """Lista as referências importadas (base, UF/região, mês, desoneração) e quantas composições/insumos cada uma tem.
    A busca usa por padrão a referência mais recente de cada base."""
    con = _con()
    try:
        ativas = {r["id"] for r in search.referencias_ativas(con)}
        rows = con.execute(
            """SELECT r.*, (SELECT count(*) FROM composicao c WHERE c.ref_id=r.id) n_comp,
                      (SELECT count(*) FROM insumo i WHERE i.ref_id=r.id) n_ins
               FROM referencia r ORDER BY base, mes_ano DESC""").fetchall()
        return [dict(referencia=_ref_txt(r), base=r["base"], localidade=r["regiao"], mes_ano=r["mes_ano"],
                     desonerado=bool(r["desonerado"]), composicoes=r["n_comp"], insumos=r["n_ins"],
                     mais_recente=r["id"] in ativas) for r in rows]
    finally:
        con.close()


@mcp.tool(annotations=LEITURA)
def buscar(texto: str, base: str = "", tipo: str = "", unidade: str = "", limite: int = 15) -> dict:
    """Busca composições e insumos por descrição (palavras em qualquer ordem, sem acento) ou por código.

    Args:
        texto: termos ou código. Ex.: "concreto fck 25", "reboco argamassa", "87292", "ED-50701".
        base: "SINAPI", "SETOP", "PROPRIA" (composições próprias) ou vazio para todas.
        tipo: "composicao", "insumo" ou vazio para ambos.
        unidade: filtra pela unidade exata (ex.: "m2", "m3").
        limite: máximo de resultados (1 a 50).
    """
    con = _con()
    try:
        ref_ids = [r["id"] for r in search.referencias_ativas(con) if not base or r["base"] == base.upper()]
        t = {"composicao": "C", "composição": "C", "insumo": "I"}.get(tipo.lower(), "")
        if base.upper() in ("PROPRIA", "PRÓPRIA"):
            total, linhas = 0, []
        else:
            total, linhas = search.buscar(con, texto, ref_ids, t, unidade, limite=max(1, min(limite, 50)))
        props = [] if (base and base.upper() not in ("PROPRIA", "PRÓPRIA")) or t == "I" else proprias.buscar(con, texto)
        props = [p for p in props if not unidade or p["unidade"].lower() == unidade.lower()]
        return dict(total=total + len(props), resultados=[dict(
            base=proprias.BASE, tipo="composicao", codigo=p["codigo"], descricao=p["descricao"], unidade=p["unidade"],
            preco=p["custo"] if not p["faltando"] else None, referencia="Composição própria (preço atual)")
            for p in props] + [dict(
            base=r["base"], tipo="composicao" if r["tipo"] == "C" else "insumo", codigo=r["codigo"],
            descricao=r["descricao"], unidade=r["unidade"], preco=r["preco"],
            preco_formula=_extra(r).get("custo_formula"),
            classe=" › ".join(x for x in (r["classe"], r["subclasse"]) if x) or None,
            referencia=_ref_txt(r)) for r in linhas])
    finally:
        con.close()


@mcp.tool(annotations=LEITURA)
def detalhar_composicao(codigo: str, base: str = "SINAPI") -> dict:
    """Composição analítica: custo unitário, divisão de custos, itens (insumos e subcomposições com coeficiente,
    preço e total), dados SETOP (produção da equipe, custo horário, fórmula) e caderno técnico SINAPI."""
    con = _con()
    try:
        tipo, c = orcamento.localizar(con, base, codigo)
        if tipo != "C":
            return dict(erro=f"Composição {codigo} não encontrada na base {base}.")
        itens = con.execute("SELECT * FROM comp_item WHERE composicao_id=? ORDER BY ordem", (c["id"],)).fetchall()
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
                        observacao="valores por hora (÷ produção da equipe)" if i["grupo"] in ("Equipamento", "Mão-de-Obra") else None)
                   for i in itens],
            caderno_tecnico=dict(situacao=modo, links=[f"{URL}/caderno/{quote(k['arquivo'])}#page={k['pagina']}" for k in cads])
            if modo else None,
            link=f"{URL}/c/{c['id']}")
    finally:
        con.close()


@mcp.tool(annotations=LEITURA)
def detalhar_insumo(codigo: str, base: str = "SINAPI") -> dict:
    """Insumo: preço, classe, família de insumos (SINAPI) e composições que o utilizam."""
    con = _con()
    try:
        tipo, i = orcamento.localizar(con, base, codigo)
        if tipo != "I":
            return dict(erro=f"Insumo {codigo} não encontrado na base {base}.")
        usado = con.execute(
            """SELECT p.codigo, p.descricao, p.unidade, it.coeficiente FROM comp_item it
               JOIN composicao p ON p.id=it.composicao_id WHERE p.ref_id=? AND it.codigo=? ORDER BY p.codigo""",
            (i["ref_id"], i["codigo"])).fetchall()
        familia = con.execute(
            """SELECT representado, descricao, unidade, coeficiente, categoria FROM familia_insumo
               WHERE ref_id=? AND representativo=(SELECT representativo FROM familia_insumo
                                                 WHERE ref_id=? AND representado=? LIMIT 1)""",
            (i["ref_id"], i["ref_id"], i["codigo"])).fetchall()
        return dict(
            base=i["base"], codigo=i["codigo"], descricao=i["descricao"], unidade=i["unidade"], preco=i["preco"],
            classe=i["classe"], origem_preco=i["origem"], referencia=_ref_txt(i),
            familia=[dict(r) for r in familia] if len(familia) > 1 else [],
            usado_em_total=len(usado), usado_em=[dict(r) for r in usado[:25]],
            link=f"{URL}/i/{i['id']}")
    finally:
        con.close()


# ================================================================ cestas
class ItemNovo(BaseModel):
    base: str = Field(description="SINAPI, SETOP ou PROPRIA (composição própria, código PROP-...)")
    codigo: str = Field(description="Código da composição ou do insumo")
    quantidade: float = Field(description="Quantidade na unidade do item")
    preco: float | None = Field(None, description="Só para itens sem preço fixo (fórmula SETOP) ou se o usuário pedir outro preço")
    macroitem: str | None = Field(None, description="Macroitem onde o item entra: número (\"2\") ou nome (\"PINTURA\"). Vazio = fim do orçamento")


def _cesta(con, cesta_id):
    c = con.execute("SELECT * FROM cesta WHERE id=?", (cesta_id,)).fetchone()
    if not c:
        raise ValueError(f"Cesta {cesta_id} não existe. Use listar_cestas ou criar_cesta.")
    return c


@mcp.tool(annotations=LEITURA)
def listar_cestas() -> list[dict]:
    """Lista as cestas (orçamentos) existentes, com número de itens e total com BDI."""
    con = _con()
    try:
        out = []
        for c in con.execute("SELECT * FROM cesta ORDER BY atualizado_em DESC").fetchall():
            itens = con.execute("SELECT * FROM cesta_item WHERE cesta_id=? AND nivel='item'", (c["id"],)).fetchall()
            _, sem, com = orcamento.totais(c["bdi"], itens)
            out.append(dict(id=c["id"], nome=c["nome"], bdi_percentual=c["bdi"], itens=len(itens),
                            total_sem_bdi=sem, total_com_bdi=com, atualizado_em=c["atualizado_em"]))
        return out
    finally:
        con.close()


@mcp.tool(annotations=LEITURA)
def ver_cesta(cesta_id: int) -> dict:
    """Itens de uma cesta com quantidade, preço, preço com BDI e total (arredondamento igual ao Excel exportado)."""
    con = _con()
    try:
        c = _cesta(con, cesta_id)
        itens = con.execute("SELECT * FROM cesta_item WHERE cesta_id=? ORDER BY ordem", (cesta_id,)).fetchall()
        linhas, sem, com = orcamento.estruturar(c["bdi"], itens)
        return dict(id=c["id"], nome=c["nome"], bdi_percentual=c["bdi"], total_sem_bdi=sem, total_com_bdi=com,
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


@mcp.tool(annotations=ESCRITA)
def criar_cesta(nome: str, bdi_percentual: float = 0) -> dict:
    """Cria uma cesta (orçamento) vazia. bdi_percentual em % (ex.: 25 para 25%)."""
    con = _con()
    try:
        with con:
            cur = con.execute("INSERT INTO cesta (nome, bdi) VALUES (?,?)", (nome.strip() or "Orçamento", bdi_percentual))
        return dict(id=cur.lastrowid, nome=nome, bdi_percentual=bdi_percentual, link=f"{URL}/cesta?id={cur.lastrowid}")
    finally:
        con.close()


@mcp.tool(annotations=ESCRITA)
def editar_cesta(cesta_id: int, nome: str | None = None, bdi_percentual: float | None = None) -> dict:
    """Renomeia a cesta e/ou altera o BDI (%)."""
    con = _con()
    try:
        _cesta(con, cesta_id)
        with con:
            if nome:
                con.execute("UPDATE cesta SET nome=? WHERE id=?", (nome.strip(), cesta_id))
            if bdi_percentual is not None:
                con.execute("UPDATE cesta SET bdi=? WHERE id=?", (bdi_percentual, cesta_id))
            orcamento.tocar(con, cesta_id)
    finally:
        con.close()
    return ver_cesta(cesta_id)


@mcp.tool(annotations=ESCRITA)
def adicionar_itens(cesta_id: int, itens: list[ItemNovo]) -> dict:
    """Adiciona vários itens à cesta. O preço é o da referência mais recente da base (não informe preco,
    exceto em itens com custo por fórmula ou quando o usuário pedir um preço diferente)."""
    con = _con()
    adicionados, erros = [], []
    try:
        _cesta(con, cesta_id)
        with con:
            for it in itens:
                titulo_id = None
                if it.macroitem:
                    titulo_id = orcamento.titulo_por_ref(con, cesta_id, it.macroitem)
                    if not titulo_id:
                        erros.append(f"{it.base} {it.codigo}: macroitem \"{it.macroitem}\" não existe (crie com criar_macroitem)")
                        continue
                tipo, row = orcamento.localizar(con, it.base, it.codigo)
                if not tipo:
                    erros.append(f"{it.base} {it.codigo}: não encontrado")
                    continue
                if row["preco_ref"] is None and it.preco is None:
                    erros.append(f"{it.base} {it.codigo}: sem preço fixo ({_extra(row).get('custo_formula') or 'sem custo'}); "
                                 "informe preco")
                    continue
                item_id = orcamento.adicionar(con, cesta_id, tipo, row, it.quantidade, it.preco, titulo_id=titulo_id)
                adicionados.append(dict(item_id=item_id, base=row["base"], codigo=row["codigo"], unidade=row["unidade"],
                                        quantidade=it.quantidade, preco=it.preco if it.preco is not None else row["preco_ref"]))
    finally:
        con.close()
    return dict(adicionados=adicionados, erros=erros, cesta=ver_cesta(cesta_id))


@mcp.tool(annotations=ESCRITA)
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


@mcp.tool(annotations=ESCRITA)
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


@mcp.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False))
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


@mcp.tool(annotations=ESCRITA)
def exportar_excel(cesta_id: int) -> dict:
    """Gera a planilha .xlsx da cesta (com fórmulas de BDI e totais) na pasta Orcamentos do projeto."""
    con = _con()
    try:
        _cesta(con, cesta_id)
        dados, nome = orcamento.gerar_excel(con, cesta_id)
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


def _detalhe_propria(con, comp_id):
    r = proprias.resumo(con, comp_id)
    c = r["comp"]
    return dict(base=proprias.BASE, codigo=c["codigo"], descricao=c["descricao"], unidade=c["unidade"], obs=c["obs"],
                custo_unitario=r["custo"], itens_sem_preco=r["faltando"], referencias=r["refs"],
                itens=[dict(base=i["base"], tipo="composicao" if i["tipo"] == "C" else "insumo", codigo=i["codigo"],
                            descricao=i["descricao"], unidade=i["unidade"], coeficiente=i["coeficiente"],
                            preco_unitario=i["preco"], total=round(i["total"], 4) if i["total"] is not None else None)
                            for i in r["itens"]],
                link=f"{URL}/propria/{c['id']}")


@mcp.tool(annotations=LEITURA)
def listar_composicoes_proprias() -> list[dict]:
    """Lista as composições próprias salvas (código, descrição, unidade, custo atual, nº de itens)."""
    con = _con()
    try:
        return [dict(codigo=c["codigo"], descricao=c["descricao"], unidade=c["unidade"], custo_unitario=c["custo"],
                     itens=c["n"], itens_sem_preco=c["faltando"], link=f"{URL}/propria/{c['id']}")
                for c in proprias.listar(con)]
    finally:
        con.close()


@mcp.tool(annotations=LEITURA)
def detalhar_composicao_propria(codigo: str) -> dict:
    """Analítica de uma composição própria (PROP-001...): itens com coeficiente, preço atual e total."""
    con = _con()
    try:
        return _detalhe_propria(con, _propria(con, codigo)["id"])
    finally:
        con.close()


@mcp.tool(annotations=ESCRITA)
def criar_composicao_propria(descricao: str, unidade: str, itens: list[ItemPropria], obs: str = "") -> dict:
    """Cria e salva uma composição própria com insumos/composições SINAPI ou SETOP e seus coeficientes.
    Ex.: desobstrução de vaso = encanador 1,0 H + auxiliar de encanador 1,0 H por UN.
    Mostre os itens e coeficientes ao usuário antes de criar."""
    con = _con()
    try:
        with con:
            cid, codigo, erros = proprias.criar(con, descricao, unidade, obs,
                                                [(i.base, i.codigo, i.coeficiente) for i in itens])
        return dict(criada=codigo, erros=erros, composicao=_detalhe_propria(con, cid))
    finally:
        con.close()


@mcp.tool(annotations=ESCRITA)
def copiar_composicao_oficial(codigo: str, base: str = "SINAPI") -> dict:
    """Cria uma composição própria editável a partir de uma composição oficial SINAPI ou SETOP (mesmos itens e
    coeficientes). Use para montar composições semelhantes: copie e depois ajuste com editar_composicao_propria.
    SETOP: equipamento e mão de obra viram coeficiente por unidade (÷ produção da equipe), como na planilha oficial."""
    con = _con()
    try:
        tipo, c = orcamento.localizar(con, base, codigo)
        if tipo != "C" or base.upper() not in ("SINAPI", "SETOP"):
            return dict(erro=f"Composição {codigo} não encontrada na base {base}.")
        with con:
            novo, erro = proprias.copiar_oficial(con, c["id"])
        if erro:
            return dict(erro=erro)
        d = _detalhe_propria(con, novo)
        return dict(criada=d["codigo"], custo_oficial=c["custo"], composicao=d)
    finally:
        con.close()


@mcp.tool(annotations=ESCRITA)
def editar_composicao_propria(codigo: str, descricao: str | None = None, unidade: str | None = None,
                              obs: str | None = None, itens: list[ItemPropria] | None = None) -> dict:
    """Altera uma composição própria. Se itens for informado, SUBSTITUI todos os itens pela nova lista.
    Orçamentos que já usam a composição não mudam (preço congelado)."""
    con = _con()
    try:
        c = _propria(con, codigo)
        erros = []
        with con:
            proprias.editar(con, c["id"], descricao, unidade, obs)
            if itens is not None:
                erros = proprias.substituir_itens(con, c["id"], [(i.base, i.codigo, i.coeficiente) for i in itens])
        return dict(erros=erros, composicao=_detalhe_propria(con, c["id"]))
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
