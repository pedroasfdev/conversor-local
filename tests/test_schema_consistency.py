# -*- coding: utf-8 -*-
"""Invariantes de core/schema.py — fonte única do layout."""
from core import schema


def test_required_e_subconjunto_de_sheets():
    for aba, obrig in schema.REQUIRED.items():
        assert aba in schema.SHEETS, f"aba '{aba}' de REQUIRED não existe em SHEETS"
        cols = set(schema.SHEETS[aba])
        faltando = set(obrig) - cols
        assert not faltando, f"aba '{aba}': obrigatórias fora de SHEETS: {faltando}"


def test_tipos_de_coluna_nao_se_sobrepoem():
    text = schema.TEXT_COLUMNS
    dec = schema.DECIMAL_COMMA_COLUMNS
    boolean = schema.BOOLEAN_COLUMNS
    gint = schema.GENERAL_INT_COLUMNS
    assert text & dec == set(), text & dec
    assert text & boolean == set(), text & boolean
    assert dec & boolean == set(), dec & boolean
    assert (text | dec | boolean) & gint == set(), gint


def test_aliases_apontam_para_colunas_existentes():
    todas = {col for cols in schema.SHEETS.values() for col in cols}
    for origem, destino in schema.ALIASES.items():
        assert destino in todas, f"alias {origem} -> {destino} (destino inexistente)"


def test_defaults_referenciam_colunas_conhecidas():
    todas = {col for cols in schema.SHEETS.values() for col in cols}
    todas.add("fator")  # coluna interna de agrupamento (default declarado)
    for col in schema.DEFAULTS:
        assert col in todas, f"DEFAULT para coluna desconhecida: {col}"


def test_sample_sql_cobre_todas_as_abas_de_produtos():
    assert set(schema.SAMPLE_SQL) == set(schema.SHEETS)


def test_clientes_required_subconjunto_das_colunas():
    assert set(schema.CLIENTES_REQUIRED) <= set(schema.CLIENTES_COLUMNS)


def test_canonicalize_columns_renomeia_aliases():
    import pandas as pd
    df = pd.DataFrame(columns=["cstICMS", "valorPMZ", "outra"])
    out = schema.canonicalize_columns(df)
    assert "cstIcms" in out.columns
    assert "valorPmz" in out.columns
    assert "outra" in out.columns
