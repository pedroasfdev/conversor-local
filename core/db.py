# -*- coding: utf-8 -*-
"""
Camada única de acesso a banco (SQLAlchemy) para todos os dialetos.

- Fallback de drivers (psycopg2 -> pg8000; firebird-driver -> fdb)
- Timeouts por dialeto, pool_pre_ping
- Execução de SQL com guarda "somente SELECT/WITH" e streaming opcional
- Introspecção leve (metadados do catálogo, não os dados)
"""
import contextlib
import os
import re
import unicodedata
from urllib.parse import quote_plus

import pandas as pd
from sqlalchemy import create_engine, inspect, text

from core.errors import ConnectionFailed, SqlNotAllowed


# --------------------------------------------------------------------------- #
# Conexão
# --------------------------------------------------------------------------- #
def _pg_driver() -> str:
    """psycopg2 se importável, senão pg8000 (puro Python — evita bloqueio de
    DLL nativa pelo Windows App Control/Smart App Control)."""
    try:
        import psycopg2  # noqa: F401
        return "psycopg2"
    except Exception:
        return "pg8000"


_FB_CLIENT_CANDIDATES = (
    os.path.expanduser("~/.local/lib/firebird/libfbclient.so.2"),
    "/usr/lib/x86_64-linux-gnu/libfbclient.so.2",
    "/usr/lib/libfbclient.so.2",
)


def _fb_configure_client() -> None:
    """Aponta o firebird-driver para a libfbclient nativa.

    O driver Python precisa da lib cliente (ao contrário do DBeaver, que usa
    JDBC). Quando ela não está instalada no sistema (sem root), usa-se a cópia
    em ~/.local/lib/firebird ou o caminho em FIREBIRD_CLIENT_LIB.
    """
    from firebird.driver import driver_config

    if driver_config.fb_client_library.value:
        return
    paths = (os.environ.get("FIREBIRD_CLIENT_LIB"),) + _FB_CLIENT_CANDIDATES
    for path in paths:
        if path and os.path.exists(path):
            _fb_preload_deps(os.path.dirname(path))
            driver_config.fb_client_library.value = path
            return


def _fb_preload_deps(libdir: str) -> None:
    """Carrega as dependências que estão ao lado da libfbclient (ex.: libtommath
    quando a lib foi copiada para um diretório fora do ld.so.cache)."""
    import ctypes
    import glob

    for dep in glob.glob(os.path.join(libdir, "libtommath.so.*")):
        try:
            ctypes.CDLL(dep, mode=ctypes.RTLD_GLOBAL)
            return
        except OSError:
            continue


def _fb_driver() -> str:
    """firebird-driver se importável, senão fdb (versões novas do
    sqlalchemy-firebird não registram mais o dialeto firebird+fdb)."""
    try:
        import firebird.driver  # noqa: F401
        _fb_configure_client()
        return "firebird"
    except Exception:
        return "fdb"


def build_url(cfg: dict):
    dbtype = cfg.get("dbtype")
    host = cfg.get("host", "localhost")
    port = cfg.get("port")
    user = quote_plus(str(cfg.get("user", "")))
    pwd = quote_plus(str(cfg.get("password", "")))
    db = cfg.get("database", "")

    if dbtype == "postgresql":
        return f"postgresql+{_pg_driver()}://{user}:{pwd}@{host}:{port or 5432}/{db}"
    if dbtype == "mysql":
        return f"mysql+pymysql://{user}:{pwd}@{host}:{port or 3306}/{db}?charset=utf8mb4"
    if dbtype == "sqlserver":
        return f"mssql+pymssql://{user}:{pwd}@{host}:{port or 1433}/{db}"
    if dbtype == "firebird":
        # "database" é o caminho do arquivo .FDB. URL.create preserva o
        # caminho verbatim (não quebra com espaços/contrabarra).
        # charset: bancos de ERP costumam ter colunas CHARACTER SET NONE com
        # bytes latin1 — ler como UTF8 (default do driver) estoura
        # UnicodeDecodeError. WIN1252 lê qualquer byte desses cadastros.
        from sqlalchemy.engine import URL
        return URL.create(
            f"firebird+{_fb_driver()}", username=cfg.get("user", ""),
            password=cfg.get("password", ""), host=host,
            port=int(port or 3050), database=str(db),
            query={"charset": cfg.get("charset") or "WIN1252"},
        )
    if dbtype == "oracle":
        # python-oracledb em modo THIN (não precisa do Instant Client).
        # O campo "Banco" aceita: nome do SERVICE (padrão, ex.: ORCLPDB1),
        # "sid:ORCLCDB" para conectar por SID, ou um DSN/EZConnect completo
        # (ex.: "host:1521/ORCLPDB1") — nesse caso host/porta são ignorados.
        from sqlalchemy.engine import URL
        raw = str(db).strip()
        query = {}
        if raw.lower().startswith("sid:"):
            query["sid"] = raw[4:].strip()
            svc = None
        elif "/" in raw or (":" in raw and not raw.lower().startswith("service:")):
            # DSN completo — vai inteiro como "database"
            return URL.create("oracle+oracledb", username=cfg.get("user", ""),
                              password=cfg.get("password", ""), database=raw)
        else:
            svc = raw[8:].strip() if raw.lower().startswith("service:") else raw
            query["service_name"] = svc
        return URL.create("oracle+oracledb", username=cfg.get("user", ""),
                          password=cfg.get("password", ""), host=host,
                          port=int(port or 1521), query=query)
    if dbtype == "sqlite":
        return f"sqlite:///{db}"
    raise ConnectionFailed(f"Tipo de banco não suportado: {dbtype}")


def make_engine(cfg: dict):
    dbtype = cfg.get("dbtype")
    connect_args = {}
    kwargs = {}
    if dbtype == "postgresql":
        connect_args = ({"connect_timeout": 5} if _pg_driver() == "psycopg2"
                        else {"timeout": 5})
    elif dbtype == "mysql":
        connect_args = {"connect_timeout": 5}
    elif dbtype == "sqlserver":
        connect_args = {"login_timeout": 5, "timeout": 60}
    elif dbtype == "oracle":
        connect_args = {"tcp_connect_timeout": 5}
    elif dbtype == "firebird":
        # NullPool: a conexão fecha ao sair do `with engine.connect()`, na MESMA
        # thread que a abriu. Guardada no pool, ela acaba sendo finalizada pelo
        # GC em outra thread e o __del__ do firebird-driver chama detach(),
        # que trava o driver (o job de geração congela no meio de um read).
        from sqlalchemy.pool import NullPool
        kwargs["poolclass"] = NullPool
    return create_engine(build_url(cfg), pool_pre_ping=True,
                         connect_args=connect_args, **kwargs)


@contextlib.contextmanager
def engine_for(cfg: dict):
    """Engine de vida curta — descarta o pool ao final.

    Sem isso cada request deixa um Engine órfão, e as conexões dele são
    fechadas pelo coletor de lixo em qualquer thread, mais tarde.
    """
    eng = make_engine(cfg)
    try:
        yield eng
    finally:
        eng.dispose()


def test_connection(cfg: dict) -> dict:
    # Firebird e Oracle não aceitam SELECT sem FROM
    probe = {"firebird": "SELECT 1 FROM RDB$DATABASE",
             "oracle": "SELECT 1 FROM DUAL"}.get(cfg.get("dbtype"), "SELECT 1")
    try:
        eng = make_engine(cfg)
        with eng.connect() as conn:
            conn.execute(text(probe))
        return {"ok": True, "message": "Conexão estabelecida com sucesso."}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "message": str(e)}


# --------------------------------------------------------------------------- #
# Execução de SQL
# --------------------------------------------------------------------------- #
_SELECT_RE = re.compile(r"^\s*(--[^\n]*\n|\s)*(select|with)\b", re.IGNORECASE)


def ensure_select(sql: str) -> None:
    """Guarda: somente SELECT/WITH. Impede DROP/DELETE/UPDATE acidentais."""
    if not _SELECT_RE.match(sql or ""):
        raise SqlNotAllowed("Apenas consultas SELECT/WITH são permitidas.")
    # bloqueia múltiplos statements (; seguido de algo além de espaço/comentário)
    tail = sql.strip().rstrip(";")
    if ";" in tail:
        raise SqlNotAllowed("Apenas um comando por consulta é permitido.")


def run_query_df(engine, sql: str, params: dict | None = None,
                 chunksize: int = 50_000) -> pd.DataFrame:
    """Executa SELECT e devolve DataFrame. Lê em chunks via cursor do servidor
    (yield_per) para não materializar duas vezes resultados grandes."""
    ensure_select(sql)
    with engine.connect() as conn:
        result = conn.execution_options(yield_per=chunksize).execute(
            text(sql), params or {})
        cols = list(result.keys())
        parts = [pd.DataFrame(chunk, columns=cols)
                 for chunk in result.partitions()]
    if not parts:
        return pd.DataFrame(columns=cols)
    return pd.concat(parts, ignore_index=True) if len(parts) > 1 else parts[0]


def run_query_rows(engine, sql: str, limit: int | None = None):
    """Executa SELECT e devolve (colunas, linhas[list[dict]]) — uso da API."""
    ensure_select(sql)
    with engine.connect() as conn:
        result = conn.execution_options(yield_per=1000).execute(text(sql))
        cols = list(result.keys())
        rows = []
        for i, r in enumerate(result):
            if limit is not None and i >= limit:
                break
            rows.append(dict(zip(cols, r)))
    return cols, rows


def run_query_preview(engine, sql: str, preview_limit: int = 20):
    """Executa UMA vez, conta todas as linhas, devolve as primeiras
    `preview_limit`. Retorna (colunas, preview, total)."""
    ensure_select(sql)
    with engine.connect() as conn:
        result = conn.execution_options(yield_per=1000).execute(text(sql))
        cols = list(result.keys())
        preview, total = [], 0
        for r in result:
            total += 1
            if len(preview) < preview_limit:
                preview.append(dict(zip(cols, r)))
    return cols, preview, total


# --------------------------------------------------------------------------- #
# Introspecção leve — lê apenas METADADOS do catálogo
# --------------------------------------------------------------------------- #
_SYS_SCHEMAS = {
    "information_schema", "pg_catalog", "pg_toast", "sys", "mysql",
    "performance_schema", "INFORMATION_SCHEMA",
}

_LIKELY_LOG = (
    "log", "audit", "histor", "hist_", "_hist", "xml", "nfe", "nfce",
    "sefaz", "evento", "fila", "tmp", "temp", "backup", "_bkp",
    "movimento", "movto", "lancto", "lancamento",
)


def _approx_counts(eng) -> dict:
    """{(schema, tabela): aprox_linhas} via catálogo (instantâneo)."""
    d = {}
    name = eng.dialect.name
    try:
        with eng.connect() as conn:
            if name == "postgresql":
                q = ("SELECT n.nspname, c.relname, c.reltuples::bigint "
                     "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                     "WHERE c.relkind IN ('r','p')")
            elif name == "mysql":
                q = ("SELECT table_schema, table_name, table_rows "
                     "FROM information_schema.tables WHERE table_type='BASE TABLE'")
            elif name in ("mssql", "sqlserver"):
                q = ("SELECT s.name, t.name, SUM(p.rows) FROM sys.tables t "
                     "JOIN sys.schemas s ON s.schema_id = t.schema_id "
                     "JOIN sys.partitions p ON p.object_id = t.object_id "
                     "AND p.index_id IN (0,1) GROUP BY s.name, t.name")
            elif name == "oracle":
                # NUM_ROWS vem das estatísticas do otimizador (pode ser NULL
                # se nunca foram coletadas) — é só estimativa, como nos outros.
                q = ("SELECT OWNER, TABLE_NAME, NUM_ROWS FROM ALL_TABLES")
            else:
                return d
            for sch, tbl, approx in conn.execute(text(q)):
                d[(sch, tbl)] = int(approx) if approx is not None and approx >= 0 else None
    except Exception:
        pass
    return d


def _oracle_user_schemas(eng) -> list:
    """Schemas de aplicação no Oracle (ALL_USERS tem centenas de contas do
    próprio banco). ORACLE_MAINTAINED='N' = criado pelo cliente."""
    try:
        with eng.connect() as conn:
            rows = conn.execute(text(
                "SELECT USERNAME FROM ALL_USERS "
                "WHERE ORACLE_MAINTAINED = 'N' ORDER BY USERNAME"))
            return [r[0] for r in rows]
    except Exception:
        return []


def inspect_tables(engine) -> dict:
    insp = inspect(engine)
    counts = _approx_counts(engine)
    if engine.dialect.name == "oracle":
        schemas = _oracle_user_schemas(engine)
    else:
        try:
            schemas = insp.get_schema_names()
        except Exception:
            schemas = [None]
    schemas = [s for s in schemas if s not in _SYS_SCHEMAS] or [None]

    tables = []
    for sch in schemas:
        try:
            names = insp.get_table_names(schema=sch)
        except Exception:
            names = []
        for tbl in names:
            approx = counts.get((sch, tbl), counts.get((None, tbl)))
            tables.append({
                "schema": sch,
                "table": tbl,
                "approx_rows": approx,
                "likely_log": any(k in tbl.lower() for k in _LIKELY_LOG),
            })
    tables.sort(key=lambda t: (t["schema"] or "", t["table"]))
    return {"ok": True, "dialect": engine.dialect.name, "tables": tables}


def inspect_columns(engine, table: str, schema_name: str | None = None) -> dict:
    insp = inspect(engine)
    try:
        pk = set(insp.get_pk_constraint(table, schema=schema_name)
                 .get("constrained_columns", []))
    except Exception:
        pk = set()
    cols = [{
        "name": c["name"],
        "type": str(c.get("type", "")),
        "nullable": bool(c.get("nullable", True)),
        "pk": c["name"] in pk,
    } for c in insp.get_columns(table, schema=schema_name)]
    return {"ok": True, "columns": cols}


def _quote(engine, ident: str) -> str:
    return engine.dialect.identifier_preparer.quote(ident)


def sample_table(engine, table: str, schema_name: str | None = None,
                 limit: int = 20) -> dict:
    qtbl = (_quote(engine, schema_name) + "." if schema_name else "") + _quote(engine, table)
    if engine.dialect.name in ("mssql", "sqlserver"):
        sql = f"SELECT TOP {int(limit)} * FROM {qtbl}"
    elif engine.dialect.name == "firebird":
        sql = f"SELECT FIRST {int(limit)} * FROM {qtbl}"
    elif engine.dialect.name == "oracle":
        sql = f"SELECT * FROM {qtbl} FETCH FIRST {int(limit)} ROWS ONLY"
    else:
        sql = f"SELECT * FROM {qtbl} LIMIT {int(limit)}"
    with engine.connect() as conn:
        result = conn.execute(text(sql))
        cols = list(result.keys())
        rows = [dict(zip(cols, r)) for r in result]
    preview = [{c: ("" if row.get(c) is None else str(row.get(c))) for c in cols}
               for row in rows]
    return {"ok": True, "columns": cols, "rows": preview}


def norm_ident(s: str) -> str:
    """Normaliza nome de coluna para casamento acento-insensível."""
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return "".join(ch for ch in s.lower() if ch.isalnum())
