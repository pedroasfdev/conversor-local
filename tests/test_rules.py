# -*- coding: utf-8 -*-
"""
Cada regra de validation/rules.validate_frames disparada com um frame mínimo.
Parte-se de um baseline limpo (sem erros nem avisos) e perturba-se um campo
por teste.
"""
import pandas as pd

from validation.rules import validate_frames


def _dados(**over):
    row = {
        "codigoProduto": 1, "eanTributavel": 7891000100103,
        "descricao": "ARROZ", "descricaoResumida": "ARROZ",
        "descricaoExpandida": "ARROZ", "unidadeVenda": "UN",
        "unidadeMedidaTributavel": "UN", "ncm": "19059090", "cest": "",
        "origemNacionalidade": "0", "fatorConversao": "1",
        "pisCstSaida": "01", "pisAliquota": "1,65",
        "cofinsCstSaida": "01", "cofinsAliquota": "1,65",
    }
    row.update(over)
    return pd.DataFrame([row])


def _agrup(**over):
    row = {"codigoProduto": 1, "ean": 7891000100103, "principal": "true"}
    row.update(over)
    return pd.DataFrame([row])


def _fiscais(**over):
    row = {"codigoProduto": 1, "cstIcms": "00",
           "aliquotaOriginal": "18,00", "aliquotaEfetiva": "18,00"}
    row.update(over)
    return pd.DataFrame([row])


def _run(dados=None, agrup=None, fiscais=None):
    return validate_frames({
        "dados": dados if dados is not None else _dados(),
        "agrupamentoEan": agrup if agrup is not None else _agrup(),
        "dadosFiscaisEstaduais": fiscais if fiscais is not None else _fiscais(),
    })


def _texto(msgs):
    return " || ".join(msgs)


# --------------------------------------------------------------------------- #
# Sanidade: baseline não dispara nada
# --------------------------------------------------------------------------- #
def test_baseline_limpo():
    errors, warnings = _run()
    assert errors == []
    assert warnings == []


# --------------------------------------------------------------------------- #
# ERROS críticos
# --------------------------------------------------------------------------- #
def test_1_codigo_produto_duplicado():
    dados = pd.concat([_dados(), _dados()], ignore_index=True)
    # ean também precisa ser único; muda o do 2º para isolar a regra 1
    errors, _ = _run(dados=dados,
                     agrup=pd.concat([_agrup(), _agrup(ean=7890000000031)],
                                     ignore_index=True))
    assert any("codigoProduto duplicado" in e for e in errors)


def test_2_ean_duplicado():
    agrup = pd.concat([_agrup(), _agrup()], ignore_index=True)
    errors, _ = _run(agrup=agrup)
    assert any("EAN(s) duplicado" in e for e in errors)


def test_3_obrigatorio_vazio():
    errors, _ = _run(dados=_dados(descricao=""))
    assert any("descricao" in e and "vazio" in e for e in errors)


def test_3_obrigatorio_ausente():
    dados = _dados().drop(columns=["ncm"])
    errors, _ = _run(dados=dados)
    assert any("ncm" in e and "ausente" in e for e in errors)


def test_4_ean_tributavel_vazio():
    errors, _ = _run(dados=_dados(eanTributavel=None))
    assert any("eanTributavel vazio" in e for e in errors)


def test_5_unidade_venda_invalida():
    errors, _ = _run(dados=_dados(unidadeVenda="abc"))
    assert any("unidadeVenda inválida" in e for e in errors)


def test_6_origem_invalida():
    errors, _ = _run(dados=_dados(origemNacionalidade="9"))
    assert any("origemNacionalidade" in e for e in errors)


def test_7_cest_invalido():
    errors, _ = _run(dados=_dados(cest="123"))
    assert any("CEST inválido" in e for e in errors)


def test_8_ncm_invalido():
    errors, _ = _run(dados=_dados(ncm="123"))
    assert any("NCM inválido" in e for e in errors)


def test_9_fator_invalido():
    errors, _ = _run(dados=_dados(fatorConversao="9999"))
    assert any("fatorConversao" in e for e in errors)


def test_10_cst_icms_vazio():
    errors, _ = _run(fiscais=_fiscais(cstIcms=""))
    assert any("cstIcms vazio" in e for e in errors)


def test_10_cst_icms_ausente():
    fiscais = _fiscais().drop(columns=["cstIcms"])
    errors, _ = _run(fiscais=fiscais)
    assert any("cstIcms" in e and "ausente" in e for e in errors)


def test_11_aliquota_obrigatoria_para_cst_00():
    errors, _ = _run(fiscais=_fiscais(cstIcms="00", aliquotaOriginal="",
                                      aliquotaEfetiva=""))
    assert any("obrigatória para CST" in e for e in errors)


def test_12_orfao_em_agrupamento():
    errors, _ = _run(agrup=_agrup(codigoProduto=99))
    assert any("não existem" in e for e in errors)


# --------------------------------------------------------------------------- #
# AVISOS
# --------------------------------------------------------------------------- #
def test_11_aviso_aliquota_deve_zerar_para_cst_60():
    # produto com CST 60 exige cest -> evitamos o aviso 15 informando cest
    _, warnings = _run(dados=_dados(cest="2106400"),
                       fiscais=_fiscais(cstIcms="60", aliquotaOriginal="18,00",
                                        aliquotaEfetiva="18,00"))
    assert any("deve estar zerada" in w for w in warnings)


def test_13_sem_ean_principal():
    _, warnings = _run(agrup=_agrup(principal="false"))
    assert any("sem EAN principal" in w for w in warnings)


def test_14_pis_cofins_nao_zerada_com_cst_diferente_de_1():
    _, warnings = _run(dados=_dados(cofinsCstSaida="02", cofinsAliquota="7,6"))
    assert any("não zerada com CST != 1" in w for w in warnings)


def test_15_cest_obrigatorio_para_cst_60():
    _, warnings = _run(dados=_dados(cest=""),
                       fiscais=_fiscais(cstIcms="60", aliquotaOriginal="0,00",
                                        aliquotaEfetiva="0,00"))
    assert any("CEST obrigatório para CST ICMS 60" in w for w in warnings)


def test_16_efetiva_maior_que_original_para_cst_20():
    _, warnings = _run(fiscais=_fiscais(cstIcms="20", aliquotaOriginal="10,00",
                                        aliquotaEfetiva="18,00"))
    assert any("menor que aliquotaOriginal" in w for w in warnings)
