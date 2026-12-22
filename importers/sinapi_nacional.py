"""Importador do SINAPI no modelo nacional (um arquivo "SINAPI_Referência_AAAA_MM.xlsx" com todos os estados).

Uso:
    python -m importers.sinapi_nacional "Source/SINAPI_11-2026"

Diferenças para o modelo antigo (importers/sinapi.py), tratadas aqui:
- preços em abas por regime (ISD/CSD sem desoneração, ICD/CCD com) e uma coluna por estado;
- o código na aba de custos é uma fórmula HYPERLINK (o valor salvo é 0): é lido do texto da fórmula;
- o analítico só tem coeficientes; o preço dos itens é montado na consulta (app/refs.py);
- composição "SEM CUSTO" vem com 0: é gravada sem preço, nunca como R$ 0,00.
As abas ISE/CSE (sem encargos sociais) não são importadas.
"""
import argparse
import json
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

import openpyxl

from app import db, refs
from importers.comum import chave, num, txt

REGIMES = {0: ("ISD", "CSD", "SEM Desoneração"), 1: ("ICD", "CCD", "COM Desoneração")}
ORIGENS = {"C": "COLETADO", "CR": "COEFICIENTE DE REPRESENTATIVIDADE"}


def achar(pasta, padrao):
    return next((p for p in sorted(Path(pasta).glob("*.xlsx")) if re.search(padrao, chave(p.name))
                 and not p.name.startswith("~$")), None)


def arquivo_referencia(pasta):
    return achar(pasta, r"^SINAPI_REFERENCIA_\d{4}_\d{2}")


def deduzir_mes(arquivo):
    m = re.search(r"_(\d{4})_(\d{2})\.xlsx$", arquivo.name, re.I)
    return f"{m[1]}-{m[2]}"


def _codigo(v):
    """87292 ou '=HYPERLINK("#"&...;87292)' -> '87292'."""
    s = txt(v)
    if s.startswith("="):
        m = re.search(r"[,;]\s*\"?(\d+)\"?\s*\)$", s)
        s = m[1] if m else ""
    return s if s.isdigit() else ""


def _linhas(ws, coluna):
    """(linhas anteriores ao cabeçalho, cabeçalho, linhas de dados), achando o cabeçalho pela coluna."""
    antes, it = [], ws.iter_rows(values_only=True)
    for r in it:
        if chave(coluna) in [chave(c) for c in r]:
            return antes, [chave(c) for c in r], it
        antes.append(r)
    raise ValueError(f"Aba {ws.title}: coluna '{coluna}' não encontrada; o modelo da planilha mudou")


def _colunas_uf(linha, aba):
    cols = {chave(c): k for k, c in enumerate(linha) if chave(c) in refs.UFS}
    if len(cols) != len(refs.UFS):
        raise ValueError(f"Aba {aba}: esperados {len(refs.UFS)} estados, encontrados {len(cols)}")
    return cols


def _valor(v, onde):
    if isinstance(v, str) and v.strip().startswith("="):
        raise ValueError(f"{onde}: preço em fórmula, o modelo da planilha mudou")
    return num(v)


def _mes_da_aba(antes):
    m = re.search(r"\b(\d{2})/(\d{4})\b", " ".join(txt(c) for r in antes[:4] for c in r[:3]))
    return f"{m[2]}-{m[1]}" if m else None


def ler(pasta, log=print):
    """Lê e confere os arquivos, sem tocar no banco."""
    f_ref = arquivo_referencia(pasta)
    if not f_ref:
        raise FileNotFoundError(f"SINAPI_Referência_AAAA_MM.xlsx não encontrado em {pasta}")
    mes = deduzir_mes(f_ref)
    wb = openpyxl.load_workbook(f_ref, read_only=True)  # com fórmulas: o código da composição só existe nelas
    d = dict(mes=mes, insumos={}, comps={}, itens=defaultdict(list), regimes={}, familias=[])

    for r in _linhas(wb["Analítico"], "CODIGO DA COMPOSICAO")[2]:
        cod = _codigo(r[1])
        if not cod:
            continue
        if not txt(r[2]):
            d["comps"][cod] = dict(grupo=txt(r[0]), descricao=txt(r[4]), unidade=txt(r[5]), sem_custo=chave(r[7]) != "COM CUSTO",
                                   situacao=txt(r[7]))
        else:
            tipo = chave(r[2])
            if tipo not in ("INSUMO", "COMPOSICAO"):
                raise ValueError(f"Analítico: tipo de item desconhecido '{r[2]}' na composição {cod}")
            d["itens"][cod].append((tipo, _codigo(r[3]), txt(r[4]), txt(r[5]), num(r[6])))
    log(f"  analítico: {len(d['comps'])} composições, {sum(map(len, d['itens'].values()))} itens")

    f_mo = achar(pasta, "MAO_DE_OBRA")
    wb_mo = openpyxl.load_workbook(f_mo, read_only=True) if f_mo else None
    for des, (a_ins, a_comp, a_mo) in REGIMES.items():
        antes, cab, linhas = _linhas(wb[a_ins], "CODIGO DO INSUMO")
        if _mes_da_aba(antes) != mes:
            raise ValueError(f"Aba {a_ins}: mês {_mes_da_aba(antes)} diferente do nome do arquivo ({mes})")
        cols = _colunas_uf(cab, a_ins)
        encargos = {uf: " ".join(f"{txt(r[4]).upper()} {num(r[k]) * 100:.2f}".replace(".", ",") for r in antes
                                 if chave(r[4]) in ("HORISTA", "MENSALISTA")) for uf, k in cols.items()}
        local = {uf: next((txt(r[k]) for r in antes if chave(r[4]) == "LOCALIDADE"), "") for uf, k in cols.items()}
        precos = {}
        for r in linhas:
            cod = _codigo(r[1])
            if cod:
                d["insumos"].setdefault(cod, dict(classe=txt(r[0]), descricao=txt(r[2]), unidade=txt(r[3]),
                                                  origem=ORIGENS.get(txt(r[4]), txt(r[4]))))
                precos[cod] = {uf: _valor(r[k], f"{a_ins} {cod}/{uf}") for uf, k in cols.items()}
        if set(precos) != set(d["insumos"]):
            raise ValueError("Os insumos com e sem desoneração não são os mesmos")

        antes, _, linhas = _linhas(wb[a_comp], "CODIGO DA COMPOSICAO")
        cols = _colunas_uf(antes[-1], a_comp)  # a UF fica na linha acima de "Custo (R$)" | "%AS"
        custos = {}
        for r in linhas:
            cod = _codigo(r[1])
            if cod:
                custos[cod] = {uf: (_valor(r[k], f"{a_comp} {cod}/{uf}"), num(r[k + 1]) or 0) for uf, k in cols.items()}
        if set(custos) != set(d["comps"]):
            raise ValueError(f"Aba {a_comp} e Analítico têm composições diferentes ({len(custos)} e {len(d['comps'])})")

        mo = {}
        if wb_mo:
            _, cab, linhas = _linhas(wb_mo[a_mo], "CODIGO DA COMPOSICAO")
            cols = _colunas_uf(cab, a_mo)
            for r in linhas:
                cod = _codigo(r[1])
                if cod:
                    mo[cod] = {uf: num(r[k]) for uf, k in cols.items()}
        d["regimes"][des] = dict(precos=precos, custos=custos, mo=mo, encargos=encargos, local=local)
        log(f"  {'com' if des else 'sem'} desoneração: {len(precos)} insumos, {len(custos)} composições, {len(cols)} estados")

    f_fam = achar(pasta, "FAMILIAS")
    if f_fam:
        ws = openpyxl.load_workbook(f_fam, read_only=True).worksheets[0]
        _, cab, linhas = _linhas(ws, "CODIGO DO INSUMO")
        cols = _colunas_uf(cab, "Coeficientes")
        for r in linhas:
            if _codigo(r[1]):
                coefs = {uf: num(r[k]) for uf, k in cols.items()}
                unico = len(set(coefs.values())) == 1
                d["familias"].append((_codigo(r[0]), _codigo(r[1]), txt(r[2]), txt(r[3]), coefs["SP"] if unico else None,
                                      txt(r[4]), None if unico else json.dumps(coefs)))
        log(f"  famílias: {len(d['familias'])}")
    return d


def conferir(d, log=print):
    """Refaz o custo das composições pelos itens, em todos os estados e regimes. Retorna o resumo."""
    res = dict(iguais=0, ate_2c=0, diferentes=[], incompletas=[], zeradas=[], sem_custo_com_valor=[])
    for des, g in d["regimes"].items():
        for uf in refs.UFS:
            for cod, c in d["comps"].items():
                oficial = g["custos"][cod][uf][0]
                if c["sem_custo"]:
                    if oficial:
                        res["sem_custo_com_valor"].append((des, uf, cod, oficial))
                    continue
                if not oficial:
                    res["zeradas"].append((des, uf, cod))
                    continue
                soma, falta = 0.0, False
                for tipo, ci, _, _, coef in d["itens"][cod]:
                    if tipo == "INSUMO":
                        p = g["precos"].get(ci, {})
                        p = p.get(uf) if p.get(uf) is not None else p.get("SP")
                    else:
                        p = g["custos"].get(ci, {}).get(uf, (None,))[0]
                    if p is None or coef is None:
                        falta = True
                    else:
                        soma += refs.truncar(p * coef)
                dif = abs(round(soma, 2) - oficial)
                if falta:
                    res["incompletas"].append((des, uf, cod, oficial, round(soma, 2)))
                elif dif < .006:
                    res["iguais"] += 1
                elif dif < .021:
                    res["ate_2c"] += 1
                else:
                    res["diferentes"].append((des, uf, cod, oficial, round(soma, 2)))
    log(f"  conferência dos custos pelos itens: {res['iguais']} iguais, {res['ate_2c']} com até 2 centavos, "
        f"{len(res['diferentes'])} diferentes, {len(res['incompletas'])} com item sem preço, {len(res['zeradas'])} com custo zero")
    return res


def gravar(con, d, log=print):
    """Grava tudo numa transação. Reimportar substitui o mês inteiro. Retorna o id da referência dona do catálogo."""
    with con:
        antiga = con.execute("SELECT DISTINCT catalogo_id FROM referencia WHERE nacional=1 AND mes_ano=?", (d["mes"],)).fetchall()
        for a in antiga:
            refs.excluir(con, a["catalogo_id"])
        dono = None
        for des, g in d["regimes"].items():
            for uf in refs.UFS:
                ref_id = db.nova_referencia(con, "SINAPI", uf, g["local"][uf], d["mes"], des,
                                            f"ENCARGOS SOCIAIS (%) {g['encargos'][uf]}")
                dono = dono or ref_id
                con.execute("UPDATE referencia SET nacional=1, catalogo_id=? WHERE id=?", (dono, ref_id))
                con.executemany(
                    "INSERT INTO insumo (ref_id, codigo, descricao, unidade, preco, origem, classe) VALUES (?,?,?,?,?,?,?)",
                    [(ref_id, cod, i["descricao"], i["unidade"], g["precos"][cod][uf], i["origem"], i["classe"])
                     for cod, i in d["insumos"].items()])
                linhas = []
                for cod, c in d["comps"].items():
                    custo, pct_sp = g["custos"][cod][uf]
                    custo = None if c["sem_custo"] else custo
                    pct_mo = g["mo"].get(cod, {}).get(uf)
                    extra = {k: v for k, v in (("situacao", c["situacao"] if c["sem_custo"] else None), ("pct_sp", pct_sp)) if v}
                    linhas.append((ref_id, cod, c["descricao"], c["unidade"], custo, c["grupo"],
                                   round(custo * pct_mo, 2) if custo and pct_mo is not None else None,
                                   json.dumps(extra, ensure_ascii=False) if extra else None))
                con.executemany("""INSERT INTO composicao (ref_id, codigo, descricao, unidade, custo, classe, custo_mo, extra)
                                   VALUES (?,?,?,?,?,?,?,?)""", linhas)
        ids = dict(con.execute("SELECT codigo, id FROM composicao WHERE ref_id=?", (dono,)).fetchall())
        con.executemany("""INSERT INTO comp_item (composicao_id, ordem, tipo_item, codigo, descricao, unidade, coeficiente)
                           VALUES (?,?,?,?,?,?,?)""",
                        ((ids[cod], k, *i) for cod, lista in d["itens"].items() for k, i in enumerate(lista, 1)))
        con.executemany("""INSERT INTO familia_insumo (ref_id, representativo, representado, descricao, unidade, coeficiente,
                                                       categoria, coef_uf) VALUES (?,?,?,?,?,?,?,?)""",
                        ((dono, *f) for f in d["familias"]))
        db.reindexar_busca(con, dono)
    return dono


def importar(pasta, con=None, log=print):
    t0 = time.time()
    d = ler(pasta, log)
    conferir(d, log)
    con = con or db.connect()
    db.init_db(con)
    dono = gravar(con, d, log)
    log(f"SINAPI {d['mes'][5:]}/{d['mes'][:4]} importado: {len(refs.UFS)} estados, com e sem desoneração, em {time.time() - t0:.0f}s")
    return dono


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pasta")
    sys.stdout.reconfigure(encoding="utf-8")
    importar(ap.parse_args().pasta)


if __name__ == "__main__":
    main()
