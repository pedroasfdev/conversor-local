# -*- coding: utf-8 -*-
"""
Validação de CONTEÚDO pré-geração (2ª linha de defesa antes do arquivo).
Regras alinhadas ao validador oficial do NovoAvanço (validation/xlsx_validator).

Retorna (errors, warnings): errors bloqueiam quando RunConfig.strict=True.
"""
import pandas as pd

from core import schema
from transforms.common import is_empty

REQUIRED_FIELDS_DADOS = [
    "pisCstSaida", "pisAliquota", "cofinsCstSaida", "cofinsAliquota",
    "descricao", "descricaoResumida", "descricaoExpandida",
    "unidadeVenda", "unidadeMedidaTributavel", "ncm", "origemNacionalidade",
]

_MAX_LISTA = 20


def _lista(cods: list) -> str:
    """Lista limitada de códigos para mensagens legíveis."""
    if len(cods) <= _MAX_LISTA:
        return str(cods)
    return f"{cods[:_MAX_LISTA]} ... (+{len(cods) - _MAX_LISTA})"


def validate_frames(frames: dict[str, pd.DataFrame]) -> tuple[list, list]:
    errors: list[str] = []
    warnings: list[str] = []

    df_dados = frames["dados"]
    df_agrup = frames["agrupamentoEan"]
    df_fiscais = frames["dadosFiscaisEstaduais"]

    # 1. codigoProduto único
    dup = df_dados["codigoProduto"].value_counts()
    dup = dup[dup > 1].index.tolist()
    if dup:
        errors.append(f"[CRÍTICO] codigoProduto duplicado(s) na aba dados: {_lista(dup)}")

    codigos_validos = set(df_dados["codigoProduto"].dropna().astype(str))

    # 2. EAN único global
    dup = df_agrup["ean"].value_counts()
    dup = dup[dup > 1].index.tolist()
    if dup:
        errors.append(f"[CRÍTICO] EAN(s) duplicado(s) em agrupamentoEan: {_lista(dup)}")

    # 3. obrigatórios na aba dados
    for field in REQUIRED_FIELDS_DADOS:
        if field not in df_dados.columns:
            errors.append(f"[CRÍTICO] Campo obrigatório ausente na aba dados: '{field}'")
            continue
        missing = df_dados.loc[df_dados[field].apply(is_empty),
                               "codigoProduto"].tolist()
        if missing:
            errors.append(f"[CRÍTICO] '{field}' vazio para codigoProduto(s): {_lista(missing)}")

    # 4. eanTributavel obrigatório
    if "eanTributavel" in df_dados.columns:
        vazio = df_dados["eanTributavel"].apply(is_empty)
        if vazio.any():
            errors.append("[CRÍTICO] eanTributavel vazio para produto(s): "
                          f"{_lista(df_dados.loc[vazio, 'codigoProduto'].tolist())}")

    # 5. unidadeVenda — 2 letras CAIXA ALTA
    if "unidadeVenda" in df_dados.columns:
        inv = df_dados.loc[df_dados["unidadeVenda"].apply(
            lambda x: not is_empty(x) and (
                len(str(x)) != 2 or not str(x).isalpha()
                or str(x) != str(x).upper())), "codigoProduto"].tolist()
        if inv:
            errors.append("[CRÍTICO] unidadeVenda inválida (2 letras CAIXA ALTA) "
                          f"para produto(s): {_lista(inv)}")

    # 6. origemNacionalidade 0–8
    if "origemNacionalidade" in df_dados.columns:
        inv = df_dados.loc[df_dados["origemNacionalidade"].apply(
            lambda x: not is_empty(x) and str(x) not in schema.VALID_ORIGEM),
            "codigoProduto"].tolist()
        if inv:
            errors.append(f"[CRÍTICO] origemNacionalidade inválida (0–8) para produto(s): {_lista(inv)}")

    # 7. CEST — 7 dígitos ou vazio
    if "cest" in df_dados.columns:
        inv = df_dados.loc[df_dados["cest"].apply(
            lambda x: not is_empty(x) and (
                not str(x).isdigit() or len(str(x)) != schema.CEST_LEN)),
            "codigoProduto"].tolist()
        if inv:
            errors.append(f"[CRÍTICO] CEST inválido (7 dígitos ou vazio) para produto(s): {_lista(inv)}")

    # 8. NCM — 8 dígitos
    if "ncm" in df_dados.columns:
        inv = df_dados.loc[df_dados["ncm"].apply(
            lambda x: not is_empty(x) and (
                not str(x).isdigit() or len(str(x)) != schema.NCM_LEN)),
            "codigoProduto"].tolist()
        if inv:
            errors.append(f"[CRÍTICO] NCM inválido (8 dígitos) para produto(s): {_lista(inv)}")

    # 9. fatores — inteiro, máx 3 dígitos
    for fcol in ("fatorConversao", "fatorConversaoEntrada"):
        if fcol in df_dados.columns:
            inv = df_dados.loc[df_dados[fcol].apply(
                lambda x: not is_empty(x) and (
                    not str(x).isdigit() or len(str(x)) > 3)),
                "codigoProduto"].tolist()
            if inv:
                errors.append(f"[CRÍTICO] {fcol} inválido (inteiro, máx 3 dígitos) "
                              f"para produto(s): {_lista(inv)}")

    # 10. cstIcms — obrigatório, 1–3 dígitos
    if "cstIcms" in df_fiscais.columns:
        vazio = df_fiscais["cstIcms"].apply(is_empty)
        if vazio.any():
            errors.append("[CRÍTICO] cstIcms vazio para produto(s): "
                          f"{_lista(df_fiscais.loc[vazio, 'codigoProduto'].tolist())}")
        inv = df_fiscais.loc[df_fiscais["cstIcms"].apply(
            lambda x: not is_empty(x) and (
                not str(x).isdigit() or len(str(x)) not in (1, 2, 3))),
            "codigoProduto"].tolist()
        if inv:
            errors.append(f"[CRÍTICO] cstIcms inválido (1–3 dígitos) para produto(s): {_lista(inv)}")
    else:
        errors.append("[CRÍTICO] Campo 'cstIcms' ausente na aba dadosFiscaisEstaduais")

    # 11. alíquotas por CST
    if "cstIcms" in df_fiscais.columns:
        cst = df_fiscais["cstIcms"].astype(str)
        for cst_val in schema.CST_EXIGE_ALIQUOTA:
            for field in ("aliquotaOriginal", "aliquotaEfetiva"):
                if field in df_fiscais.columns:
                    probs = df_fiscais.loc[
                        (cst == cst_val) & df_fiscais[field].apply(is_empty),
                        "codigoProduto"].tolist()
                    if probs:
                        errors.append(f"[CRÍTICO] {field} obrigatória para CST "
                                      f"{cst_val}, falta para: {_lista(probs)}")
        for cst_val in schema.CST_ZERA_ALIQUOTA:
            for field in ("aliquotaOriginal", "aliquotaEfetiva"):
                if field in df_fiscais.columns:
                    nonzero = ~df_fiscais[field].astype(str).isin(
                        ["", "0", "0,00", "0.00"])
                    probs = df_fiscais.loc[(cst == cst_val) & nonzero,
                                           "codigoProduto"].tolist()
                    if probs:
                        warnings.append(f"[AVISO] {field} deve estar zerada para "
                                        f"CST {cst_val}: {_lista(probs)}")

    # 12. agrupamentoEan: codigoProduto deve existir na aba dados
    agrup_cods = df_agrup["codigoProduto"].dropna().astype(str)
    orfaos = agrup_cods[~agrup_cods.isin(codigos_validos)].unique().tolist()
    if orfaos:
        errors.append("[CRÍTICO] codigoProduto(s) em agrupamentoEan não existem "
                      f"em dados: {_lista(orfaos)}")

    # 13. pelo menos 1 EAN principal por produto
    if "principal" in df_agrup.columns:
        com_principal = set(df_agrup.loc[
            df_agrup["principal"].astype(str).str.lower().isin(("true", "s")),
            "codigoProduto"].astype(str))
        sem = [c for c in codigos_validos if c not in com_principal]
        if sem:
            warnings.append(f"[AVISO] Produto(s) sem EAN principal: {_lista(sem)}")

    # 14. PIS/COFINS alíquota zerada quando CST != 1
    for cst_col, aliq_col in (("pisCstSaida", "pisAliquota"),
                              ("cofinsCstSaida", "cofinsAliquota")):
        if cst_col in df_dados.columns and aliq_col in df_dados.columns:
            not1 = ~df_dados[cst_col].astype(str).isin(("1", "01"))
            nonzero = ~df_dados[aliq_col].astype(str).isin(
                ("0", "0,00", "0.00", ""))
            probs = df_dados.loc[not1 & nonzero, "codigoProduto"].tolist()
            if probs:
                warnings.append(f"[AVISO] {aliq_col} não zerada com CST != 1: {_lista(probs)}")

    # 15. CEST obrigatório quando CST ICMS = 60
    if "cstIcms" in df_fiscais.columns and "cest" in df_dados.columns:
        cods_60 = set(df_fiscais.loc[
            df_fiscais["cstIcms"].astype(str) == "60", "codigoProduto"])
        if cods_60:
            sem_cest = df_dados.loc[
                df_dados["codigoProduto"].isin(cods_60)
                & df_dados["cest"].apply(is_empty), "codigoProduto"].tolist()
            if sem_cest:
                warnings.append("[AVISO] CEST obrigatório para CST ICMS 60, "
                                f"falta para: {_lista(sem_cest)}")

    # 16. aliquotaEfetiva < aliquotaOriginal para CST 20
    if {"cstIcms", "aliquotaOriginal", "aliquotaEfetiva"} <= set(df_fiscais.columns):
        cst20 = df_fiscais[df_fiscais["cstIcms"].astype(str) == "20"]
        for _, row in cst20.iterrows():
            try:
                orig = float(str(row["aliquotaOriginal"]).replace(",", "."))
                efet = float(str(row["aliquotaEfetiva"]).replace(",", "."))
                if efet >= orig:
                    warnings.append(
                        f"[AVISO] Produto {row['codigoProduto']}: aliquotaEfetiva "
                        f"({efet}) deve ser menor que aliquotaOriginal ({orig}) "
                        "para CST 20")
            except (ValueError, TypeError):
                pass

    return errors, warnings
