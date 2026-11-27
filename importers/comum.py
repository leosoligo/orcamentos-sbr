"""Utilitários compartilhados pelos importadores."""
import re
import unicodedata

import openpyxl


def num(v):
    """Converte '1.234,56' / '0.219178' / 8.5 / '' em float (ou None)."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace("%", "")
    if not s:
        return None
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def txt(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return re.sub(r"\s+", " ", str(v)).strip()


def chave(s):
    """Normaliza nome de coluna: sem acento, maiúsculo, espaços simples."""
    s = unicodedata.normalize("NFKD", txt(s)).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", s).upper().strip()


def ler_tabela(caminho, coluna_ancora, aba=0):
    """Itera linhas de uma planilha como dicts, localizando o cabeçalho pela
    coluna `coluna_ancora`. Colunas repetidas recebem sufixo #2, #3...

    Retorna (linhas_meta, gerador_de_dicts).
    """
    wb = openpyxl.load_workbook(caminho, read_only=True, data_only=True)
    ws = wb.worksheets[aba] if isinstance(aba, int) else wb[aba]
    rows = ws.iter_rows(values_only=True)
    meta, header = [], None
    for r in rows:
        ks = [chave(c) for c in r]
        if chave(coluna_ancora) in ks:
            header, vistos = [], {}
            for k in ks:
                vistos[k] = vistos.get(k, 0) + 1
                header.append(k if vistos[k] == 1 else f"{k}#{vistos[k]}")
            break
        linha = " ".join(txt(c) for c in r if c not in (None, ""))
        if linha:
            meta.append(linha)
    if header is None:
        raise ValueError(f"Cabeçalho '{coluna_ancora}' não encontrado em {caminho}")

    def gen():
        for r in rows:
            if all(c in (None, "") for c in r):
                continue
            yield dict(zip(header, r))

    return meta, gen()
