# -*- coding: utf-8 -*-
"""Guarda 'somente SELECT/WITH' de core/db.ensure_select."""
import pytest

from core.db import ensure_select
from core.errors import SqlNotAllowed


@pytest.mark.parametrize("sql", [
    "DROP TABLE produtos",
    "DELETE FROM produtos",
    "UPDATE produtos SET preco = 0",
    "INSERT INTO produtos VALUES (1)",
    "TRUNCATE produtos",
    "",
])
def test_rejeita_nao_select(sql):
    with pytest.raises(SqlNotAllowed):
        ensure_select(sql)


def test_rejeita_multiplos_statements():
    with pytest.raises(SqlNotAllowed):
        ensure_select("SELECT 1; DROP TABLE produtos")


def test_aceita_select_simples():
    ensure_select("SELECT * FROM produtos")   # não levanta


def test_aceita_with_cte():
    ensure_select("WITH x AS (SELECT 1) SELECT * FROM x")


def test_aceita_comentarios_iniciais():
    ensure_select("-- comentário\nSELECT * FROM produtos")


def test_aceita_select_terminando_com_ponto_e_virgula():
    ensure_select("SELECT * FROM produtos;")   # 1 statement só
