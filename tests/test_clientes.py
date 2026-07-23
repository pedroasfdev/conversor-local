# -*- coding: utf-8 -*-
"""Validação e normalização da planilha de clientes."""
import pandas as pd

from core import schema
from transforms.clientes import (transform_clientes, validar_cpf,
                                  validar_cnpj, _normalizar_cpfcnpj)

CPF_VALIDO = "52998224725"
CNPJ_VALIDO = "11222333000181"


# --------------------------------------------------------------------------- #
# dígitos verificadores
# --------------------------------------------------------------------------- #
def test_validar_cpf():
    assert validar_cpf(CPF_VALIDO) is True
    assert validar_cpf("11111111111") is False   # todos iguais
    assert validar_cpf("52998224724") is False    # dígito trocado


def test_validar_cnpj():
    assert validar_cnpj(CNPJ_VALIDO) is True
    assert validar_cnpj("11222333000180") is False


# --------------------------------------------------------------------------- #
# zero-padding do documento
# --------------------------------------------------------------------------- #
def test_normalizar_cpfcnpj_padding():
    assert len(_normalizar_cpfcnpj("123")) == 11         # <=10 -> CPF 11
    assert len(_normalizar_cpfcnpj("123456789012")) == 14  # 12-13 -> CNPJ 14
    assert _normalizar_cpfcnpj("") == ""


# --------------------------------------------------------------------------- #
# tipoPessoa derivado do tamanho do documento
# --------------------------------------------------------------------------- #
def test_tipo_pessoa_derivado_do_documento():
    df = pd.DataFrame([
        {"codigoCliente": 1, "cpfCnpj": CPF_VALIDO, "tipoPessoa": "",
         "nomeRazaoSocial": "FULANO"},
        {"codigoCliente": 2, "cpfCnpj": CNPJ_VALIDO, "tipoPessoa": "",
         "nomeRazaoSocial": "EMPRESA LTDA"},
    ])
    validos, invalidos = transform_clientes(df)
    assert invalidos.empty
    tp = dict(zip(validos["codigoCliente"].astype(str), validos["tipoPessoa"]))
    assert tp["1"] == "1"   # 11 dígitos -> pessoa física
    assert tp["2"] == "2"   # 14 dígitos -> pessoa jurídica


# --------------------------------------------------------------------------- #
# CPF inválido -> clientesInvalidos com motivo
# --------------------------------------------------------------------------- #
def test_cpf_invalido_vai_para_invalidos():
    df = pd.DataFrame([{"codigoCliente": 1, "cpfCnpj": "11111111111",
                        "tipoPessoa": "1", "nomeRazaoSocial": "FULANO"}])
    validos, invalidos = transform_clientes(df)
    assert validos.empty
    assert len(invalidos) == 1
    assert "CPF" in invalidos.iloc[0]["motivoRejeicao"]
    assert "motivoRejeicao" in invalidos.columns


# --------------------------------------------------------------------------- #
# e-mail inválido -> fallback + rastro na observação
# --------------------------------------------------------------------------- #
def test_email_invalido_usa_fallback_e_registra_observacao():
    df = pd.DataFrame([{"codigoCliente": 1, "cpfCnpj": CPF_VALIDO,
                        "tipoPessoa": "1", "nomeRazaoSocial": "FULANO",
                        "email": "isso-nao-e-email"}])
    validos, _ = transform_clientes(df)
    linha = validos.iloc[0]
    assert linha["email"] == schema.EMAIL_FALLBACK
    assert "EMAIL_INVALIDO:" in linha["observacao"]


# --------------------------------------------------------------------------- #
# limiteCompra negativo -> inválido
# --------------------------------------------------------------------------- #
def test_limite_compra_negativo_vai_para_invalidos():
    df = pd.DataFrame([{"codigoCliente": 1, "cpfCnpj": CPF_VALIDO,
                        "tipoPessoa": "1", "nomeRazaoSocial": "FULANO",
                        "limiteCompra": "-100"}])
    validos, invalidos = transform_clientes(df)
    assert validos.empty
    assert "limiteCompra negativo" in invalidos.iloc[0]["motivoRejeicao"]
