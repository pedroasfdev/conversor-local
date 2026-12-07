# -*- coding: utf-8 -*-
"""Helpers de common.py e transforms por aba (eans, fiscais, dados)."""
import pandas as pd
import pytest

from core.config import RunConfig
from transforms import common as c
from transforms.dados import transform_dados
from transforms.eans import transform_eans
from transforms.fiscais import transform_fiscais


# --------------------------------------------------------------------------- #
# common.clean_text
# --------------------------------------------------------------------------- #
def test_clean_text_remove_acentos_e_caixa_alta():
    assert c.clean_text("Ração Nutrição") == "RACAO NUTRICAO"


def test_clean_text_ecommercial_removido_e_ponto_preservado():
    # '&' e removido; '.' e caractere permitido e permanece
    assert c.clean_text("A&W 1.5L") == "AW 1.5L"


def test_clean_text_virgula_e_removida_pelo_filtro():
    # OBS: a virgula nao esta na lista de caracteres permitidos, entao e
    # removida pelo regex ANTES do replace(',', '.') -- o replace vira no-op.
    assert c.clean_text("1,5L") == "15L"


def test_clean_text_truncagem():
    assert c.clean_text("A" * 200, 140) == "A" * 140
    assert c.clean_text("B" * 100, 40) == "B" * 40


# --------------------------------------------------------------------------- #
# common.fmt_ncm / fmt_cest
# --------------------------------------------------------------------------- #
def test_fmt_ncm_zero_padding_e_vazio():
    assert c.fmt_ncm("1905") == "00001905"
    assert c.fmt_ncm("19059090") == "19059090"
    assert c.fmt_ncm("") == ""
    assert c.fmt_ncm(None) == ""


def test_fmt_cest_zero_invalido():
    assert c.fmt_cest("0") == ""          # "0" e invalido -> vazio
    assert c.fmt_cest("2106400") == "2106400"
    assert c.fmt_cest("64") == "0000064"  # zero-padding p/ 7
    assert c.fmt_cest("") == ""


# --------------------------------------------------------------------------- #
# common.normalize_bool / format_decimal
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("entrada,esperado", [
    ("S", "true"), ("sim", "true"), ("1", "true"), (True, "true"),
    ("N", "false"), ("nao", "false"), ("0", "false"), (False, "false"),
])
def test_normalize_bool(entrada, esperado):
    assert c.normalize_bool(entrada) == esperado


def test_normalize_bool_default_para_desconhecido():
    assert c.normalize_bool("talvez") == "false"
    assert c.normalize_bool("talvez", default="true") == "true"


def test_format_decimal_virgula_e_default():
    assert c.format_decimal("10.5") == "10,50"
    assert c.format_decimal("1,5") == "1,50"
    assert c.format_decimal("") == ""                 # default vazio
    assert c.format_decimal("abc", "0,00") == "0,00"  # nao numerico -> default


# --------------------------------------------------------------------------- #
# transform_eans -- dedup global + eleicao de principal
# --------------------------------------------------------------------------- #
def test_transform_eans_dedup_global_prioriza_principal():
    df = pd.DataFrame([
        {"codigoProduto": 1, "ean": "7891000100103", "principal": "false"},
        {"codigoProduto": 2, "ean": "7891000100103", "principal": "true"},
    ])
    out = transform_eans(df)
    assert len(out) == 1
    assert out.iloc[0]["codigoProduto"] == 2


def test_transform_eans_sem_externo_interno_e_principal():
    df = pd.DataFrame([{"codigoProduto": 5, "ean": "5", "principal": "false"}])
    out = transform_eans(df)
    assert out.iloc[0]["principal"] == "true"


def test_transform_eans_com_externo_interno_vira_false():
    df = pd.DataFrame([
        {"codigoProduto": 9, "ean": "9", "principal": "false"},
        {"codigoProduto": 9, "ean": "7890000000031", "principal": "false"},
    ])
    out = transform_eans(df).sort_values("ean").reset_index(drop=True)
    principais = dict(zip(out["ean"].astype(str), out["principal"]))
    assert principais["9"] == "false"
    assert principais["7890000000031"] == "true"


# --------------------------------------------------------------------------- #
# transform_fiscais -- CST 10/70->60 e zeragem de aliquota
# --------------------------------------------------------------------------- #
def _cfg():
    return RunConfig(numero_loja=1, estado_id="MG")


def test_transform_fiscais_cst_10_70_viram_60():
    df = pd.DataFrame([
        {"codigoProduto": 1, "cstIcms": "10", "aliquotaOriginal": "18",
         "aliquotaEfetiva": "18", "estadoId": "MG"},
        {"codigoProduto": 2, "cstIcms": "70", "aliquotaOriginal": "18",
         "aliquotaEfetiva": "18", "estadoId": "MG"},
    ])
    out = transform_fiscais(df, _cfg())
    assert list(out["cstIcms"]) == ["60", "60"]


def test_transform_fiscais_cst_zera_aliquotas():
    df = pd.DataFrame([
        {"codigoProduto": 1, "cstIcms": "60", "aliquotaOriginal": "18",
         "aliquotaEfetiva": "18", "estadoId": "MG"},
        {"codigoProduto": 2, "cstIcms": "40", "aliquotaOriginal": "12",
         "aliquotaEfetiva": "12", "estadoId": "SP"},
    ])
    out = transform_fiscais(df, _cfg())
    assert list(out["aliquotaOriginal"]) == ["0,00", "0,00"]
    assert list(out["aliquotaEfetiva"]) == ["0,00", "0,00"]


def test_transform_fiscais_estado_fallback_do_config():
    df = pd.DataFrame([{"codigoProduto": 1, "cstIcms": "00",
                        "aliquotaOriginal": "18", "aliquotaEfetiva": "18",
                        "estadoId": ""}])
    out = transform_fiscais(df, RunConfig(estado_id="SP"))
    assert out.iloc[0]["estadoId"] == "SP"


# --------------------------------------------------------------------------- #
# transform_dados -- descricao invalida vira itemInvalido
# --------------------------------------------------------------------------- #
def _dados_row(codigo="1", descricao="ARROZ", ean="7891000100103"):
    return {
        "codigoProduto": codigo, "eanTributavel": ean, "descricao": descricao,
        "unidadeVenda": "UN", "ncm": "19059090", "cest": "",
        "pisCstSaida": "01", "pisAliquota": "1,65",
        "cofinsCstSaida": "02", "cofinsAliquota": "7,6",
        "origemNacionalidade": "0",
    }


def test_transform_dados_descricao_so_especiais_vai_para_invalidos():
    df = pd.DataFrame([
        _dados_row("1", "ARROZ"),
        _dados_row("2", "***"),
    ])
    validos, invalidos = transform_dados(df)
    assert len(validos) == 1
    assert len(invalidos) == 1
    assert invalidos.iloc[0]["motivo"] == "descrição inválida"


def test_transform_dados_codigo_ausente_vai_para_invalidos():
    df = pd.DataFrame([_dados_row("abc", "ARROZ")])
    validos, invalidos = transform_dados(df)
    assert len(validos) == 0
    assert "codigoProduto" in invalidos.iloc[0]["motivo"]


def test_transform_dados_incide_pis_cofins_derivado_do_cst():
    df = pd.DataFrame([
        _dados_row("1", "COM PIS"),
        {**_dados_row("2", "SEM PIS"), "pisCstSaida": "07",
         "cofinsCstSaida": "07"},
    ])
    validos, _ = transform_dados(df)
    m = dict(zip(validos["codigoProduto"].astype(str), validos["incidePisCofins"]))
    assert m["1"] == "true"
    assert m["2"] == "false"


@pytest.mark.parametrize("entrada,esperado", [
    ("05/03/1980", "05/03/1980"),            # BR: dia primeiro
    ("13/01/2020", "13/01/2020"),
    ("5/3/1980", "05/03/1980"),
    ("05-03-1980", "05/03/1980"),
    ("1980-03-05", "05/03/1980"),            # ISO: ano-mês-dia
    ("1980-03-05 00:00:00", "05/03/1980"),
    ("1980-3-5T10:00:00", "05/03/1980"),
    (pd.Timestamp("1980-03-05"), "05/03/1980"),
    ("", ""), (None, ""), (pd.NaT, ""), ("lixo", ""),
])
def test_format_date_dia_primeiro_e_iso(entrada, esperado):
    assert c.format_date(entrada) == esperado
