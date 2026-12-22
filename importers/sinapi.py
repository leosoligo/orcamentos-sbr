"""Importador SINAPI (insumos, composições sintético/analítico e famílias).

Uso:
    python -m importers.sinapi "Source/SINAPI_01-2024_MG_NaoDesonerado" [--uf MG] [--mes 2024-01] [--desonerado 0]

UF, mês e desoneração são deduzidos do nome dos arquivos quando omitidos.
"""
import argparse
import re
import sys
import time
from pathlib import Path

from app import db
from importers.comum import ler_tabela, num, txt


def _achar(pasta: Path, padrao: str, obrigatorio=True):
    achados = sorted(p for p in pasta.glob("*.xlsx") if re.search(padrao, p.name, re.I))
    if not achados and obrigatorio:
        raise FileNotFoundError(f"Nenhum arquivo '{padrao}' em {pasta}")
    return achados[0] if achados else None


def deduzir_metadados(arquivo: Path):
    m = re.search(r"_([A-Z]{2})_(\d{4})(\d{2})_(Nao)?Desonerado", arquivo.name, re.I)
    if not m:
        return None, None, None
    return m.group(1).upper(), f"{m.group(2)}-{m.group(3)}", 0 if m.group(4) else 1


def importar(pasta, uf=None, mes_ano=None, desonerado=None, con=None, log=print):
    pasta = Path(pasta)
    t0 = time.time()
    f_ins = _achar(pasta, r"Preco_Ref_Insumos")
    f_sin = _achar(pasta, r"Composicoes_Sintetico", obrigatorio=False)
    f_ana = _achar(pasta, r"Composicoes_Analitico")
    f_fam = _achar(pasta, r"Fam[ií]lia", obrigatorio=False)

    d_uf, d_mes, d_des = deduzir_metadados(f_ana)
    uf, mes_ano = uf or d_uf, mes_ano or d_mes
    desonerado = d_des if desonerado is None else desonerado
    if not (uf and mes_ano and desonerado is not None):
        raise ValueError("Informe --uf, --mes e --desonerado (não deduzidos do nome do arquivo)")

    con = con or db.connect()
    db.init_db(con)
    with con:
        # ---- Insumos
        meta, linhas = ler_tabela(f_ins, "CODIGO")
        localidade = next((m.split(":", 1)[1].strip() for m in meta if m.upper().startswith("LOCALIDADE")), "")
        encargos = next((m for m in meta if "ENCARGOS" in m.upper()), "")
        ref_id = db.nova_referencia(con, "SINAPI", uf, localidade, mes_ano, desonerado, encargos)

        insumos = []
        for r in linhas:
            cod = txt(r.get("CODIGO"))
            if not cod.isdigit():
                continue
            insumos.append((ref_id, cod, txt(r.get("DESCRICAO DO INSUMO")),
                            txt(r.get("UNIDADE DE MEDIDA")), num(r.get("PRECO MEDIANO R$"))))
        con.executemany("INSERT INTO insumo (ref_id, codigo, descricao, unidade, preco) VALUES (?,?,?,?,?)", insumos)
        log(f"  insumos: {len(insumos)}")

        # ---- Famílias de insumos (classe do insumo)
        if f_fam:
            _, linhas = ler_tabela(f_fam, "COD. INSUMO REPRESENTATIVO")
            fam = []
            for r in linhas:
                rep = txt(r.get("COD. INSUMO REPRESENTATIVO"))
                if not rep.isdigit():
                    continue
                fam.append((ref_id, rep, txt(r.get("COD. INSUMO REPRESENTADO")), txt(r.get("DESCRICAO DO INSUMO")),
                            txt(r.get("UNIDADE DE CALCULO")),
                            num(next((v for k, v in r.items() if k.startswith("COEFICIENTE")), None)),
                            txt(r.get("CATEGORIA")), txt(r.get("MACRO-CLASSE"))))
            con.executemany("""INSERT INTO familia_insumo
                (ref_id, representativo, representado, descricao, unidade, coeficiente, categoria, macro_classe)
                VALUES (?,?,?,?,?,?,?,?)""", fam)
            con.execute("""UPDATE insumo SET classe = (
                               SELECT macro_classe FROM familia_insumo f
                               WHERE f.ref_id = insumo.ref_id AND f.representado = insumo.codigo LIMIT 1)
                           WHERE ref_id = ?""", (ref_id,))
            log(f"  famílias: {len(fam)}")

        # ---- Composições (analítico: cabeçalho + itens)
        _, linhas = ler_tabela(f_ana, "CODIGO DA COMPOSICAO")
        comp_ids, n_itens, ordem = {}, 0, 0
        origem_insumo = {}
        for r in linhas:
            cod = txt(r.get("CODIGO DA COMPOSICAO"))
            if not cod.isdigit():
                continue
            tipo_item = txt(r.get("TIPO ITEM")).upper()
            if not tipo_item:
                cur = con.execute(
                    """INSERT INTO composicao (ref_id, codigo, descricao, unidade, custo, origem, classe, classe_sigla,
                           tipo, agrupador, custo_mo, custo_mat, custo_equip, custo_terc, custo_outros, vinculo)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (ref_id, cod, txt(r.get("DESCRICAO DA COMPOSICAO")), txt(r.get("UNIDADE")),
                     num(r.get("CUSTO TOTAL")), txt(r.get("ORIGEM DE PRECO")),
                     txt(r.get("DESCRICAO DA CLASSE")), txt(r.get("SIGLA DA CLASSE")),
                     txt(r.get("DESCRICAO DO TIPO 1")),
                     " - ".join(x for x in (txt(r.get("CODIGO DO AGRUPADOR")), txt(r.get("DESCRICAO DO AGRUPADOR"))) if x),
                     num(r.get("CUSTO MAO DE OBRA")), num(r.get("CUSTO MATERIAL")), num(r.get("CUSTO EQUIPAMENTO")),
                     num(r.get("CUSTO SERVICOS TERCEIROS")), num(r.get("CUSTO OUTROS")), txt(r.get("VINCULO"))))
                comp_ids[cod], ordem = cur.lastrowid, 0
                continue
            if cod not in comp_ids:
                continue
            ordem += 1
            cod_item, origem = txt(r.get("CODIGO ITEM")), txt(r.get("ORIGEM DE PRECO ITEM"))
            con.execute(
                """INSERT INTO comp_item (composicao_id, ordem, tipo_item, codigo, descricao, unidade, origem,
                       coeficiente, preco_unit, custo) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (comp_ids[cod], ordem, tipo_item, cod_item, txt(r.get("DESCRICAO ITEM")),
                 txt(r.get("UNIDADE ITEM")), origem, num(r.get("COEFICIENTE")),
                 num(r.get("PRECO UNITARIO")), num(r.get("CUSTO TOTAL#2"))))
            if tipo_item == "INSUMO":
                origem_insumo[cod_item] = origem
            n_itens += 1
        con.executemany("UPDATE insumo SET origem=? WHERE ref_id=? AND codigo=?",
                        [(o, ref_id, c) for c, o in origem_insumo.items()])
        log(f"  composições (analítico): {len(comp_ids)}  itens: {n_itens}")

        # ---- Sintético: completa composições ausentes do analítico
        if f_sin:
            _, linhas = ler_tabela(f_sin, "CODIGO DA COMPOSICAO")
            extras = 0
            for r in linhas:
                cod = txt(r.get("CODIGO DA COMPOSICAO"))
                if not cod.isdigit() or cod in comp_ids:
                    continue
                con.execute(
                    """INSERT INTO composicao (ref_id, codigo, descricao, unidade, custo, origem, classe, classe_sigla, tipo, vinculo)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (ref_id, cod, txt(r.get("DESCRICAO DA COMPOSICAO")), txt(r.get("UNIDADE")),
                     num(r.get("CUSTO TOTAL")), txt(r.get("ORIGEM DE PRECO")), txt(r.get("DESCRICAO DA CLASSE")),
                     txt(r.get("SIGLA DA CLASSE")), txt(r.get("DESCRICAO DO TIPO 1")), txt(r.get("VINCULO"))))
                comp_ids[cod] = None
                extras += 1
            log(f"  composições só no sintético: {extras}")

        db.reindexar_busca(con, ref_id)
    log(f"SINAPI {uf} {mes_ano} {'desonerado' if desonerado else 'não desonerado'} importado (ref {ref_id}) em {time.time() - t0:.0f}s")
    return ref_id


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pasta")
    ap.add_argument("--uf")
    ap.add_argument("--mes", help="AAAA-MM")
    ap.add_argument("--desonerado", type=int, choices=(0, 1))
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    importar(a.pasta, a.uf, a.mes, a.desonerado)


if __name__ == "__main__":
    main()
