# -*- coding: utf-8 -*-
"""
Histórico de processamentos (SQLite) — auditoria simples, sem usuários.

Guarda o que foi rodado, sobre quais arquivos e o impacto em linhas.
O banco fica em data/planilhas.db e é criado na primeira gravação.
"""
import json
import os
import sqlite3
import threading
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_DIR = os.path.join(BASE_DIR, "data")
DB_PATH = os.path.join(DB_DIR, "planilhas.db")

_lock = threading.Lock()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS historico (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    ts                TEXT    NOT NULL,
    operacao          TEXT    NOT NULL,
    operacao_label    TEXT    NOT NULL DEFAULT '',
    arquivo_alvo      TEXT    NOT NULL DEFAULT '',
    arquivo_ref       TEXT    NOT NULL DEFAULT '',
    linhas_total      INTEGER NOT NULL DEFAULT 0,
    linhas_casadas    INTEGER NOT NULL DEFAULT 0,
    linhas_sem_match  INTEGER NOT NULL DEFAULT 0,
    linhas_alteradas  INTEGER NOT NULL DEFAULT 0,
    celulas_alteradas INTEGER NOT NULL DEFAULT 0,
    detalhes          TEXT    NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS ix_historico_ts ON historico(ts DESC);
"""

_CAMPOS = ("arquivo_alvo", "arquivo_ref", "linhas_total", "linhas_casadas",
           "linhas_sem_match", "linhas_alteradas", "celulas_alteradas")


def _connect() -> sqlite3.Connection:
    os.makedirs(DB_DIR, exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=10)
    con.row_factory = sqlite3.Row
    con.executescript(_SCHEMA)
    return con


def record(operacao: str, operacao_label: str, dados: dict) -> None:
    """Grava uma execução. Falha aqui nunca derruba o processamento."""
    linha = {c: dados.get(c) or 0 for c in _CAMPOS[2:]}
    linha["arquivo_alvo"] = str(dados.get("arquivo_alvo") or "")
    linha["arquivo_ref"] = str(dados.get("arquivo_ref") or "")
    try:
        with _lock, _connect() as con:
            con.execute(
                "INSERT INTO historico (ts, operacao, operacao_label, "
                "arquivo_alvo, arquivo_ref, linhas_total, linhas_casadas, "
                "linhas_sem_match, linhas_alteradas, celulas_alteradas, "
                "detalhes) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (datetime.now().isoformat(timespec="seconds"), operacao,
                 operacao_label, linha["arquivo_alvo"], linha["arquivo_ref"],
                 linha["linhas_total"], linha["linhas_casadas"],
                 linha["linhas_sem_match"], linha["linhas_alteradas"],
                 linha["celulas_alteradas"],
                 json.dumps(dados.get("detalhes") or {}, ensure_ascii=False)))
    except sqlite3.Error:
        pass


def list_recent(limit: int = 100, offset: int = 0) -> dict:
    try:
        with _lock, _connect() as con:
            total = con.execute("SELECT COUNT(*) FROM historico").fetchone()[0]
            rows = con.execute(
                "SELECT * FROM historico ORDER BY id DESC LIMIT ? OFFSET ?",
                (max(1, min(limit, 500)), max(0, offset))).fetchall()
        itens = []
        for r in rows:
            d = dict(r)
            try:
                d["detalhes"] = json.loads(d.get("detalhes") or "{}")
            except json.JSONDecodeError:
                d["detalhes"] = {}
            itens.append(d)
        return {"ok": True, "total": total, "items": itens}
    except sqlite3.Error as e:
        return {"ok": False, "message": str(e), "total": 0, "items": []}


def clear() -> dict:
    try:
        with _lock, _connect() as con:
            con.execute("DELETE FROM historico")
        return {"ok": True}
    except sqlite3.Error as e:
        return {"ok": False, "message": str(e)}
