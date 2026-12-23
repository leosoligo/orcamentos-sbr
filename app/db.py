"""Conexão e schema do banco SQLite.

O banco fica fora do OneDrive (~/.consultareferencias) para evitar
conflitos de sincronização com o arquivo aberto.
"""
import os
import re
import sqlite3
from pathlib import Path

DATA_DIR = Path(os.environ.get("CONSULTAREF_DATA", Path.home() / ".consultareferencias"))
DB_PATH = DATA_DIR / "referencias.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS referencia (
    id           INTEGER PRIMARY KEY,
    base         TEXT NOT NULL,              -- SINAPI | SETOP
    uf           TEXT NOT NULL,              -- MG, SP...
    regiao       TEXT NOT NULL DEFAULT '',   -- SETOP: CENTRAL...; SINAPI: localidade
    mes_ano      TEXT NOT NULL,              -- AAAA-MM
    desonerado   INTEGER NOT NULL,           -- 0/1
    info         TEXT,                       -- encargos, observações
    importado_em TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    UNIQUE (base, uf, regiao, mes_ano, desonerado)
);

CREATE TABLE IF NOT EXISTS insumo (
    id        INTEGER PRIMARY KEY,
    ref_id    INTEGER NOT NULL REFERENCES referencia(id) ON DELETE CASCADE,
    codigo    TEXT NOT NULL,
    descricao TEXT NOT NULL,
    unidade   TEXT,
    preco     REAL,
    origem    TEXT,
    classe    TEXT,                          -- MATERIAL | MAO DE OBRA | EQUIPAMENTO...
    UNIQUE (ref_id, codigo)
);

CREATE TABLE IF NOT EXISTS composicao (
    id           INTEGER PRIMARY KEY,
    ref_id       INTEGER NOT NULL REFERENCES referencia(id) ON DELETE CASCADE,
    codigo       TEXT NOT NULL,
    descricao    TEXT NOT NULL,
    unidade      TEXT,
    custo        REAL,
    origem       TEXT,
    classe       TEXT,                       -- SINAPI: classe; SETOP: capítulo
    classe_sigla TEXT,
    tipo         TEXT,                       -- SINAPI: tipo 1; SETOP: subcapítulo
    agrupador    TEXT,
    custo_mo     REAL,
    custo_mat    REAL,
    custo_equip  REAL,
    custo_terc   REAL,
    custo_outros REAL,
    vinculo      TEXT,
    producao     REAL,                       -- SETOP: produção da equipe (un/h)
    custo_horario REAL,                      -- SETOP: custo horário da execução
    extra        TEXT,                       -- JSON com dados específicos da base
    UNIQUE (ref_id, codigo)
);

CREATE TABLE IF NOT EXISTS comp_item (
    id            INTEGER PRIMARY KEY,
    composicao_id INTEGER NOT NULL REFERENCES composicao(id) ON DELETE CASCADE,
    ordem         INTEGER NOT NULL,
    tipo_item     TEXT NOT NULL,             -- INSUMO | COMPOSICAO
    grupo         TEXT,                      -- SETOP: Equipamento/Mão de obra/Material...
    codigo        TEXT NOT NULL,
    descricao     TEXT,
    unidade       TEXT,
    origem        TEXT,
    coeficiente   REAL,
    preco_unit    REAL,
    custo         REAL,
    extra         TEXT                       -- JSON (SETOP: utilização, encargos, fórmula...)
);
CREATE INDEX IF NOT EXISTS ix_comp_item_comp ON comp_item(composicao_id);
CREATE INDEX IF NOT EXISTS ix_comp_item_cod  ON comp_item(codigo);

CREATE TABLE IF NOT EXISTS familia_insumo (
    ref_id          INTEGER NOT NULL REFERENCES referencia(id) ON DELETE CASCADE,
    representativo  TEXT NOT NULL,
    representado    TEXT NOT NULL,
    descricao       TEXT,
    unidade         TEXT,
    coeficiente     REAL,
    categoria       TEXT,
    macro_classe    TEXT
);
CREATE INDEX IF NOT EXISTS ix_familia_rep ON familia_insumo(ref_id, representativo);
CREATE INDEX IF NOT EXISTS ix_familia_red ON familia_insumo(ref_id, representado);

-- Índice de busca: uma linha por insumo/composição.
CREATE VIRTUAL TABLE IF NOT EXISTS busca USING fts5(
    codigo, descricao,
    tipo UNINDEXED, item_id UNINDEXED, ref_id UNINDEXED,
    tokenize = "unicode61 remove_diacritics 2",
    prefix = '2 3 4'
);

-- Itens do usuário guardam base+código (não ids), pois os ids mudam a cada reimportação.
CREATE TABLE IF NOT EXISTS cesta (
    id            INTEGER PRIMARY KEY,
    nome          TEXT NOT NULL,
    bdi           REAL NOT NULL DEFAULT 0,      -- %
    criado_em     TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    atualizado_em TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS cesta_item (
    id         INTEGER PRIMARY KEY,
    cesta_id   INTEGER NOT NULL REFERENCES cesta(id) ON DELETE CASCADE,
    ordem      INTEGER NOT NULL,
    base       TEXT NOT NULL,
    tipo       TEXT NOT NULL,                   -- C | I
    codigo     TEXT NOT NULL,
    descricao  TEXT,
    unidade    TEXT,
    preco      REAL,                            -- preço unitário (editável)
    quantidade REAL NOT NULL DEFAULT 1,
    referencia TEXT                             -- ex.: "SINAPI MG 01/2024 Não des."
);
CREATE INDEX IF NOT EXISTS ix_cesta_item ON cesta_item(cesta_id, ordem);

CREATE TABLE IF NOT EXISTS favorito (
    base TEXT NOT NULL, codigo TEXT NOT NULL, tipo TEXT NOT NULL, descricao TEXT,
    criado_em TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    PRIMARY KEY (base, codigo)
);
CREATE TABLE IF NOT EXISTS recente (
    base TEXT NOT NULL, codigo TEXT NOT NULL, tipo TEXT NOT NULL, descricao TEXT,
    visto_em TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    PRIMARY KEY (base, codigo)
);

-- Preferências do app (ex.: ref_SINAPI = referência padrão).
CREATE TABLE IF NOT EXISTS categoria (          -- grupos de orçamentos criados pelo usuário (SBR, SMEC...)
    id   INTEGER PRIMARY KEY,
    nome TEXT NOT NULL UNIQUE COLLATE NOCASE
);

CREATE TABLE IF NOT EXISTS config (chave TEXT PRIMARY KEY, valor TEXT NOT NULL);

-- Cadernos técnicos SINAPI: página onde cada composição aparece.
CREATE TABLE IF NOT EXISTS caderno_ref (
    codigo    TEXT NOT NULL,
    arquivo   TEXT NOT NULL,
    pagina    INTEGER NOT NULL,
    principal INTEGER NOT NULL,                 -- 1 = ficha da composição
    PRIMARY KEY (codigo, arquivo, pagina)
);
"""


def norm_busca(s):
    """Separa números de letras para o índice: '25MPA' -> '25 MPA', '14X19' -> '14 X 19'.
    Assim números casam por igualdade na busca ('25' não traz '250')."""
    return re.sub(r"(?<=\d)(?=[^\W\d_])|(?<=[^\W\d_])(?=\d)", " ", s or "")


def connect(path: Path = DB_PATH, check_same_thread=True) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, check_same_thread=check_same_thread, timeout=60)  # espera uma importação terminar
    con.row_factory = sqlite3.Row
    con.create_function("norm_busca", 1, norm_busca, deterministic=True)
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA journal_mode = WAL")
    return con


def init_db(con: sqlite3.Connection) -> None:
    con.executescript(SCHEMA)
    # migração aditiva: dados do orçamento (antes "cesta")
    cols = {r["name"] for r in con.execute("PRAGMA table_info(cesta)")}
    for col, ddl in (("os", "TEXT NOT NULL DEFAULT ''"), ("obs", "TEXT NOT NULL DEFAULT ''"),
                     ("status", "TEXT NOT NULL DEFAULT 'Em elaboração'")):
        if col not in cols:
            con.execute(f"ALTER TABLE cesta ADD COLUMN {col} {ddl}")
    if "extra" not in {r["name"] for r in con.execute("PRAGMA table_info(cesta_item)")}:
        con.execute("ALTER TABLE cesta_item ADD COLUMN extra TEXT")  # analítica congelada (composição própria)
    if "nivel" not in {r["name"] for r in con.execute("PRAGMA table_info(cesta_item)")}:
        con.execute("ALTER TABLE cesta_item ADD COLUMN nivel TEXT NOT NULL DEFAULT 'item'")  # item | titulo (macroitem)
    # catálogo compartilhado (SINAPI nacional) e data-base de cada orçamento
    cols = {r["name"] for r in con.execute("PRAGMA table_info(referencia)")}
    if "catalogo_id" not in cols:
        con.execute("ALTER TABLE referencia ADD COLUMN catalogo_id INTEGER")  # quem guarda itens, busca e famílias
        con.execute("UPDATE referencia SET catalogo_id=id")
        con.execute("CREATE INDEX IF NOT EXISTS ix_referencia_cat ON referencia(catalogo_id)")
    if "nacional" not in cols:
        con.execute("ALTER TABLE referencia ADD COLUMN nacional INTEGER NOT NULL DEFAULT 0")
    if "coef_uf" not in {r["name"] for r in con.execute("PRAGMA table_info(familia_insumo)")}:
        con.execute("ALTER TABLE familia_insumo ADD COLUMN coef_uf TEXT")  # JSON {UF: coef} quando varia por estado
    cols = {r["name"] for r in con.execute("PRAGMA table_info(cesta)")}
    for col in ("ref_sinapi", "ref_setop"):
        if col not in cols:
            con.execute(f"ALTER TABLE cesta ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
    if "categoria_id" not in cols:
        con.execute("ALTER TABLE cesta ADD COLUMN categoria_id INTEGER REFERENCES categoria(id) ON DELETE SET NULL")
    # orçamento finalizado: o próprio banco recusa mudanças, venham do site, do MCP ou de uma tela antiga aberta
    if "finalizado_em" not in cols:
        con.execute("ALTER TABLE cesta ADD COLUMN finalizado_em TEXT")
    msg = "SELECT RAISE(ABORT, 'Orçamento finalizado: reabra-o para editar.')"
    preso = "(SELECT finalizado_em FROM cesta WHERE id={}.cesta_id) IS NOT NULL"
    for nome, quando, cond in (
            ("item_incluir", "INSERT ON cesta_item", preso.format("NEW")),
            ("item_alterar", "UPDATE ON cesta_item", preso.format("OLD")),
            ("item_excluir", "DELETE ON cesta_item", preso.format("OLD")),
            ("cesta_excluir", "DELETE ON cesta", "OLD.finalizado_em IS NOT NULL"),
            ("cesta_alterar", "UPDATE OF nome, bdi, os, obs, ref_sinapi, ref_setop ON cesta", "OLD.finalizado_em IS NOT NULL")):
        con.execute(f"CREATE TRIGGER IF NOT EXISTS trava_{nome} BEFORE {quando} WHEN {cond} BEGIN {msg}; END")
    from app import refs
    for base in refs.BASES:  # fixa a referência padrão e a data-base antes que outra importação chegue
        ref = refs.padrao(con, base)
        if ref:
            con.execute("INSERT OR IGNORE INTO config (chave, valor) VALUES (?,?)", ("ref_" + base, refs.chave(ref)))
            con.execute(f"UPDATE cesta SET ref_{base.lower()}=? WHERE ref_{base.lower()}='' AND finalizado_em IS NULL", (refs.chave(ref),))
    from app.proprias import DDL  # import tardio: evita ciclo db -> web -> db
    con.executescript(DDL)
    con.commit()


def nova_referencia(con, base, uf, regiao, mes_ano, desonerado, info=None) -> int:
    """Cria a referência, substituindo uma importação anterior idêntica."""
    old = con.execute(
        "SELECT id FROM referencia WHERE base=? AND uf=? AND regiao=? AND mes_ano=? AND desonerado=?",
        (base, uf, regiao, mes_ano, int(desonerado)),
    ).fetchone()
    if old:
        from app import refs
        refs.excluir(con, old["id"])
    cur = con.execute(
        "INSERT INTO referencia (base, uf, regiao, mes_ano, desonerado, info) VALUES (?,?,?,?,?,?)",
        (base, uf, regiao, mes_ano, int(desonerado), info),
    )
    con.execute("UPDATE referencia SET catalogo_id=id WHERE id=?", (cur.lastrowid,))
    return cur.lastrowid


def reindexar_busca(con, ref_id: int) -> None:
    con.execute("DELETE FROM busca WHERE ref_id=?", (ref_id,))
    con.execute(
        "INSERT INTO busca (codigo, descricao, tipo, item_id, ref_id) "
        "SELECT codigo, norm_busca(descricao), 'I', id, ref_id FROM insumo WHERE ref_id=?",
        (ref_id,),
    )
    con.execute(
        "INSERT INTO busca (codigo, descricao, tipo, item_id, ref_id) "
        "SELECT codigo, norm_busca(descricao), 'C', id, ref_id FROM composicao WHERE ref_id=?",
        (ref_id,),
    )
