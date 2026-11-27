"""Importador SETOP (tabela de serviços + relatório de composições).

Uso:
    python -m importers.setop "Source/SETOP_01-2024" [--uf MG] [--regiao CENTRAL] [--mes 2024-01] [--desonerado 0]

Região, mês e desoneração são deduzidos do nome dos arquivos
(ex.: 202401_CENTRAL_SEM_DESONERACAO_XLS_SERVICOS.xlsx) quando omitidos.
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

import openpyxl

from app import db
from importers.comum import chave, ler_tabela, num, txt

# Seção do relatório -> classe do insumo (None = subcomposição)
SECOES = {
    "Equipamento": "EQUIPAMENTO",
    "Mão-de-Obra": "MAO DE OBRA",
    "Materiais": "MATERIAL",
    "Serviços": None,
    "Itens de Transporte": "TRANSPORTE",
}
RE_ITEM = re.compile(r"^([A-Z]+-\d+)\s+(.*)$", re.S)
RE_SERVICO = re.compile(r"^Serviço:\s*(\S+)\s*-\s*(.*)$", re.S)


def _achar(pasta: Path, sufixo: str) -> Path:
    achados = sorted(pasta.glob(f"*_XLS_{sufixo}.xlsx"))
    if not achados:
        raise FileNotFoundError(f"Nenhum arquivo *_XLS_{sufixo}.xlsx em {pasta}")
    return achados[0]


def deduzir_metadados(arquivo: Path):
    m = re.match(r"(\d{4})(\d{2})_(.+?)_(SEM|COM)_DESONERACAO", arquivo.name, re.I)
    if not m:
        return None, None, None
    return m.group(3).upper(), f"{m.group(1)}-{m.group(2)}", 0 if m.group(4).upper() == "SEM" else 1


def ler_servicos(arquivo: Path):
    """Tabela de preços: códigos numéricos são capítulos/subcapítulos.
    Um grupo seguido de outro grupo é capítulo; seguido de serviço, subcapítulo."""
    _, linhas = ler_tabela(arquivo, "CODIGO", aba=-1)
    linhas = [(txt(r.get("CODIGO")), txt(r.get("DESCRICAO DO SERVICO")), txt(r.get("UNIDADE")), r.get("CUSTO UNITARIO"))
              for r in linhas]
    # o cabeçalho se repete ao longo da planilha
    linhas = [l for l in linhas if l[0] and l[1] and chave(l[0]) != "CODIGO"]
    servicos, capitulo, subcapitulo = {}, "", ""
    for i, (cod, desc, unid, preco) in enumerate(linhas):
        if cod.isdigit():
            prox_grupo = i + 1 < len(linhas) and linhas[i + 1][0].isdigit()
            if prox_grupo:
                capitulo, subcapitulo = desc, ""
            else:
                subcapitulo = desc
            continue
        servicos[cod] = dict(descricao=desc, unidade=unid, preco=num(preco), capitulo=capitulo, subcapitulo=subcapitulo)
    return servicos


def ler_composicoes(arquivo: Path):
    """Percorre o relatório em blocos e devolve a lista de composições."""
    ws = openpyxl.load_workbook(arquivo, read_only=True, data_only=True).worksheets[-1]
    comps, cur, secao, cols, relatorio = [], None, None, {}, ""

    def ultimo_num(cells):
        return next((num(v) for _, v in reversed(cells) if num(v) is not None), None)

    def formula(cells, chave_extra):
        """Serviços de transporte trazem valores em função da distância (ex.: '3,06X + 3,06')."""
        v = txt(cells[-1][1])
        if num(v) is None and "X" in v:
            cur["extra"][chave_extra] = v

    for r in ws.iter_rows(values_only=True):
        cells = [(j, v) for j, v in enumerate(r) if v not in (None, "")]
        if not cells:
            continue
        s = txt(cells[0][1])

        if s.startswith("RELATÓRIO DE COMPOSIÇÃO"):
            relatorio = s.split(" PARA ", 1)[-1]
            continue
        m = RE_SERVICO.match(s)
        if m:
            unid = next((txt(v).split(":", 1)[1].strip() for _, v in cells[1:] if txt(v).startswith("Unidade:")), "")
            cur = dict(codigo=m.group(1), descricao=txt(m.group(2)), unidade=unid, relatorio=relatorio,
                       itens=[], totais={}, extra={})
            comps.append(cur)
            secao = None
            continue
        if cur is None:
            continue
        if s in SECOES and len(cells) > 2:
            secao, cols = s, {txt(v): j for j, v in cells[1:]}
            continue
        if s.startswith("Total de"):
            cur["totais"][secao] = ultimo_num(cells)
            continue
        if s == "Custo Horário da Execução":
            cur["custo_horario"] = ultimo_num(cells)
            continue
        if s == "Produção da Equipe":
            cur["producao"] = ultimo_num(cells)
            formula(cells, "producao_formula")
            continue
        if s == "Custo Unitário da Execução":
            cur["extra"]["custo_unit_execucao"] = ultimo_num(cells)
            formula(cells, "custo_execucao_formula")
            continue
        if s.startswith("Fator de"):
            sigla = "fic" if "Chuva" in s else "fit"
            cur["extra"][sigla] = num(cells[1][1]) if len(cells) > 1 else None
            cur["extra"][f"valor_{sigla}"] = ultimo_num(cells)
            continue
        if any("Custo Unitário do serviço" in txt(v) for _, v in cells):
            cur["custo"] = ultimo_num(cells)
            formula(cells, "custo_formula")
            if s.startswith("Este serviço"):
                cur["extra"]["metodologia"] = s
            continue
        m = RE_ITEM.match(s)
        if m and secao and cells[0][0] == 1:
            g = lambda label: r[cols[label]] if label in cols and cols[label] < len(r) else None
            it = dict(grupo=secao, codigo=m.group(1), descricao=txt(m.group(2)), extra={})
            if secao == "Equipamento":
                it.update(unidade="h", coeficiente=num(g("Consumo")), preco_unit=num(g("Vl. Hr. Prod")),
                          custo=num(g("Custo Horário")))
                it["extra"] = dict(ut_prod=num(g("Ut. Pr")), ut_improd=num(g("Ut. Impr")),
                                   vl_hr_improd=num(g("Vl. Hr. Imp")))
            elif secao == "Mão-de-Obra":
                it.update(unidade="h", coeficiente=num(g("Consumo")), preco_unit=num(g("Custo Mão de Obra")),
                          custo=num(g("Custo Horário")))
                it["extra"] = dict(nr_salarios=num(g("Nr.Salários")), encargos=num(g("Encargos(%)")))
            elif secao == "Itens de Transporte":
                it.update(unidade=txt(g("Unid.")), coeficiente=num(g("Consumo")), preco_unit=num(g("Unitário")),
                          custo=num(g("Custo Total")))
                it["extra"] = dict(formula=txt(g("Fórmula")), x1=num(g("X1")), x2=num(g("X2")), densidade=num(g("Dens.")))
            else:
                it.update(unidade=txt(g("Unid.")), coeficiente=num(g("Consumo")), preco_unit=num(g("Custo Unitário")),
                          custo=num(g("Custo Total")))
            cur["itens"].append(it)
    return comps


def importar(pasta, uf="MG", regiao=None, mes_ano=None, desonerado=None, con=None, log=print):
    pasta = Path(pasta)
    t0 = time.time()
    f_serv, f_comp = _achar(pasta, "SERVICOS"), _achar(pasta, "COMPOSICAO")
    d_reg, d_mes, d_des = deduzir_metadados(f_serv)
    regiao, mes_ano = regiao or d_reg, mes_ano or d_mes
    desonerado = d_des if desonerado is None else desonerado
    if not (regiao and mes_ano and desonerado is not None):
        raise ValueError("Informe --regiao, --mes e --desonerado (não deduzidos do nome do arquivo)")

    servicos = ler_servicos(f_serv)
    log(f"  serviços na tabela de preços: {len(servicos)}")
    comps = ler_composicoes(f_comp)
    log(f"  composições no relatório: {len(comps)}")

    con = con or db.connect()
    db.init_db(con)
    with con:
        ref_id = db.nova_referencia(con, "SETOP", uf, regiao, mes_ano, desonerado)
        insumos, n_itens, vistos = {}, 0, set()
        for c in comps:
            if c["codigo"] in vistos:
                log(f"  aviso: composição duplicada ignorada: {c['codigo']}")
                continue
            vistos.add(c["codigo"])
            s = servicos.get(c["codigo"], {})
            t = c["totais"]
            prod = c.get("producao") or None
            ex = c["extra"]
            ex["relatorio"] = c["relatorio"]
            cur = con.execute(
                """INSERT INTO composicao (ref_id, codigo, descricao, unidade, custo, classe, tipo,
                       custo_mo, custo_mat, custo_equip, custo_terc, custo_outros, producao, custo_horario, extra)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (ref_id, c["codigo"], s.get("descricao") or c["descricao"], s.get("unidade") or c["unidade"],
                 c.get("custo"), s.get("capitulo"), s.get("subcapitulo"),
                 t["Mão-de-Obra"] / prod if prod and t.get("Mão-de-Obra") is not None else None,
                 t.get("Materiais"),
                 t["Equipamento"] / prod if prod and t.get("Equipamento") is not None else None,
                 t.get("Serviços"),
                 (t.get("Itens de Transporte") or 0) + (ex.get("valor_fic") or 0) + (ex.get("valor_fit") or 0) or None,
                 prod, c.get("custo_horario"), json.dumps(ex, ensure_ascii=False)))
            comp_id = cur.lastrowid
            for ordem, it in enumerate(c["itens"], 1):
                classe = SECOES[it["grupo"]]
                con.execute(
                    """INSERT INTO comp_item (composicao_id, ordem, tipo_item, grupo, codigo, descricao, unidade,
                           coeficiente, preco_unit, custo, extra) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (comp_id, ordem, "COMPOSICAO" if classe is None else "INSUMO", it["grupo"], it["codigo"],
                     it["descricao"], it["unidade"], it["coeficiente"], it["preco_unit"], it["custo"],
                     json.dumps(it["extra"], ensure_ascii=False) if it["extra"] else None))
                n_itens += 1
                if classe and it["codigo"] not in insumos:
                    insumos[it["codigo"]] = (ref_id, it["codigo"], it["descricao"], it["unidade"], it["preco_unit"], classe)
        # Serviços da tabela sem composição publicada (ex.: itens em %)
        sem_comp = [(ref_id, cod, s["descricao"], s["unidade"], s["preco"], s["capitulo"], s["subcapitulo"])
                    for cod, s in servicos.items() if cod not in vistos]
        con.executemany("INSERT INTO composicao (ref_id, codigo, descricao, unidade, custo, classe, tipo) VALUES (?,?,?,?,?,?,?)",
                        sem_comp)
        con.executemany("INSERT INTO insumo (ref_id, codigo, descricao, unidade, preco, classe) VALUES (?,?,?,?,?,?)",
                        insumos.values())
        log(f"  itens: {n_itens}  insumos: {len(insumos)}  serviços sem composição: {len(sem_comp)}")
        db.reindexar_busca(con, ref_id)
    log(f"SETOP {uf} {regiao} {mes_ano} {'desonerado' if desonerado else 'não desonerado'} importado (ref {ref_id}) em {time.time() - t0:.0f}s")
    return ref_id


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pasta")
    ap.add_argument("--uf", default="MG")
    ap.add_argument("--regiao")
    ap.add_argument("--mes", help="AAAA-MM")
    ap.add_argument("--desonerado", type=int, choices=(0, 1))
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    importar(a.pasta, a.uf, a.regiao, a.mes, a.desonerado)


if __name__ == "__main__":
    main()
