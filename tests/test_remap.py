# -*- coding: utf-8 -*-
"""Unitário de transforms/remap_pesaveis.py (compute_remap, apply_remap)."""
import pandas as pd

from core import schema
from transforms.remap_pesaveis import (apply_remap, compute_remap,
                                        _rebuild_agrupamento)


def _dados(rows):
    """rows: (codigo, ean, pesavel_bool)."""
    return pd.DataFrame([
        {"codigoProduto": cod, "eanTributavel": ean,
         "tipoPesoVariavel": "true" if pes else "false",
         "vendaFracionada": "false", "descricao": f"P{cod}"}
        for cod, ean, pes in rows
    ])


# --------------------------------------------------------------------------- #
# compute_remap
# --------------------------------------------------------------------------- #
def test_compute_remap_sem_pesaveis():
    df = _dados([("1", "7891000100103", False),
                 ("2", "7890000000031", False)])
    assert compute_remap(df) == {}


def test_compute_remap_pesavel_ean_curto_vira_codigo():
    # pesável cód 2 com EAN '123' (curto) e diferente do código -> 2 vira 123
    df = _dados([("1", "7891000100103", False),
                 ("2", "123", True)])
    assert compute_remap(df) == {2: 123}


def test_compute_remap_dois_pesaveis_mesmo_ean_primeiro_ganha():
    df = _dados([("2", "123", True),
                 ("5", "123", True)])
    remap = compute_remap(df)
    assert remap == {2: 123}   # o segundo pesável não recebe o mesmo EAN


def test_compute_remap_conflito_codigo_recebe_max_mais_n():
    # cód 2 (pesável) assume o EAN 123; cód 123 (normal) colide -> MAX+1 = 124
    df = _dados([("2", "123", True),
                 ("123", "7899999999994", False)])
    remap = compute_remap(df)
    assert remap[2] == 123
    assert remap[123] == 124


def test_compute_remap_pula_colisoes_ao_atribuir_novo_codigo():
    # cód 2 -> 123 ; cód 123 colide. MAX=124 (existe 124). Próximo livre = 125.
    df = _dados([("2", "123", True),
                 ("123", "7899999999994", False),
                 ("124", "7899999999987", False)])
    remap = compute_remap(df)
    assert remap[2] == 123
    assert remap[123] == 125   # 124 já existe, pula para 125


# --------------------------------------------------------------------------- #
# _rebuild_agrupamento
# --------------------------------------------------------------------------- #
def test_rebuild_agrupamento_ean_sintetico_acompanha_codigo_novo():
    agrup = pd.DataFrame([
        {"codigoProduto": 2, "ean": "2", "principal": "true",
         "fator": 1, "precoVenda": ""},
    ])
    out = _rebuild_agrupamento(agrup, {2: 123})
    assert out.iloc[0]["codigoProduto"] == 123
    assert out.iloc[0]["ean"] == "123"      # EAN sintético acompanhou


def test_rebuild_agrupamento_dedup_e_principal_maior_ean():
    agrup = pd.DataFrame([
        {"codigoProduto": 2, "ean": "2", "principal": "false",
         "fator": 1, "precoVenda": ""},
        {"codigoProduto": 2, "ean": "7890000000031", "principal": "false",
         "fator": 1, "precoVenda": ""},
        {"codigoProduto": 2, "ean": "7890000000031", "principal": "false",
         "fator": 1, "precoVenda": ""},   # duplicado -> dedup
    ])
    out = _rebuild_agrupamento(agrup, {2: 123})
    assert len(out) == 2   # dedup do EAN repetido
    principal = out.loc[out["principal"] == "true", "ean"].iloc[0]
    assert principal == "7890000000031"   # maior EAN numérico é o principal


# --------------------------------------------------------------------------- #
# apply_remap (integração dos dois + aba codigosAlterados)
# --------------------------------------------------------------------------- #
def test_apply_remap_gera_codigos_alterados_e_reescreve_frames():
    frames = {
        "dados": _dados([("2", "123", True),
                         ("123", "7899999999994", False)]),
        "agrupamentoEan": pd.DataFrame([
            {"codigoProduto": 2, "ean": "2", "principal": "true",
             "fator": 1, "precoVenda": ""},
            {"codigoProduto": 123, "ean": "7899999999994", "principal": "true",
             "fator": 1, "precoVenda": ""},
        ]),
        "precos": pd.DataFrame([
            {"codigoProduto": 2}, {"codigoProduto": 123}]),
    }
    alterados = apply_remap(frames)
    assert list(alterados.columns) == schema.COLS_ALTERADOS
    pares = {(r.codigoOriginal, r.novoCodigoProduto)
             for r in alterados.itertuples()}
    assert pares == {(2, 123), (123, 124)}
    # os frames foram reescritos com os códigos novos
    assert set(frames["precos"]["codigoProduto"]) == {123, 124}
