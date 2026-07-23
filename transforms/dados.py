# -*- coding: utf-8 -*-
"""Aba `dados`: normalização + separação de itens inválidos (com motivo)."""
import re

import pandas as pd

from core import schema
from transforms import common as c


def _descricao_invalida(text) -> bool:
    """True quando a descrição não tem nenhuma letra/número."""
    if not text or str(text).strip() == "":
        return True
    return not bool(re.search(r"[A-Z0-9]", str(text).upper()))


def transform_dados(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Recebe o frame `produtos` (colunas de destino) e retorna
    (df_validos, df_invalidos). df_invalidos ganha a coluna `motivo`."""
    df = schema.canonicalize_columns(df.copy())

    def col(name, default=""):
        return df[name] if name in df.columns else pd.Series([default] * len(df),
                                                             index=df.index)

    # códigos
    df["codigoProduto"] = pd.to_numeric(df["codigoProduto"],
                                        errors="coerce").astype("Int64")
    df["eanTributavel"] = pd.to_numeric(
        col("eanTributavel").apply(c.only_digits), errors="coerce"
    ).astype("Int64")
    df["codigoAlternativo"] = col("codigoAlternativo").apply(c.safe_str)

    # descrições
    df["descricao"] = col("descricao").apply(
        lambda x: c.clean_text(x, schema.DESC_MAX))
    resumida = col("descricaoResumida").apply(
        lambda x: c.clean_text(x, schema.DESC_RESUMIDA_MAX))
    df["descricaoResumida"] = resumida.where(
        resumida != "", df["descricao"].str[:schema.DESC_RESUMIDA_MAX])
    df["descricaoExpandida"] = df["descricao"]

    # booleanos
    for b in ("bloqueadoVenda", "tipoPesoVariavel", "vendaFracionada",
              "composto"):
        df[b] = col(b, "false").apply(lambda x: c.normalize_bool(x, "false"))

    # unidades
    df["unidadeVenda"] = col("unidadeVenda").apply(c.fmt_unidade)
    df["unidadeMedidaTributavel"] = col(
        "unidadeMedidaTributavel", None).where(
        col("unidadeMedidaTributavel").apply(c.safe_str) != "",
        df["unidadeVenda"]).apply(c.fmt_unidade)

    # marca
    df["marca"] = col("marca").apply(
        lambda x: c.safe_str(x) or schema.DEFAULTS["marca"])

    # quantidades / fatores / fixos
    df["quantidadeMaxima"] = schema.DEFAULTS["quantidadeMaxima"]
    df["quantidadeMinima"] = schema.DEFAULTS["quantidadeMinima"]
    df["idConcentrador"] = df["codigoProduto"]
    df["etiquetaGondola"] = schema.DEFAULTS["etiquetaGondola"]
    df["etiquetaSeguranca"] = schema.DEFAULTS["etiquetaSeguranca"]
    df["consultaRapida"] = schema.DEFAULTS["consultaRapida"]
    df["fatorConversao"] = c.to_int_capped(col("fatorConversao", 1))
    df["fatorConversaoEntrada"] = c.to_int_capped(col("fatorConversaoEntrada", 1))

    # fiscais básicos
    df["codigoAnp"] = col("codigoAnp").apply(c.fmt_anp)
    df["pesoKg"] = pd.to_numeric(col("pesoKg", None), errors="coerce")
    df["origemNacionalidade"] = (
        pd.to_numeric(col("origemNacionalidade", 0), errors="coerce")
        .fillna(0).astype(int).clip(0, 8))
    df["cest"] = col("cest").apply(c.fmt_cest)
    df["ncm"] = col("ncm").apply(c.fmt_ncm)

    # PIS/COFINS — preserva o que o extractor resolveu; fallback CST 7.
    def _fill_cst(name, fallback="7"):
        return col(name).apply(lambda x: c.safe_str(x) or fallback)

    df["pisCstSaida"] = _fill_cst("pisCstSaida")
    df["cofinsCstSaida"] = _fill_cst("cofinsCstSaida")

    def _cst_is_1(v) -> bool:
        return c.safe_str(v) in ("1", "01")

    def _aliquota(aliq, cst):
        # alíquota só quando CST = 1; senão zero
        s = c.safe_str(aliq).replace(",", ".")
        return s if (_cst_is_1(cst) and s) else "0"

    df["pisAliquota"] = [
        _aliquota(a, t) for a, t in zip(col("pisAliquota", "0"),
                                        df["pisCstSaida"])]
    df["cofinsAliquota"] = [
        _aliquota(a, t) for a, t in zip(col("cofinsAliquota", "0"),
                                        df["cofinsCstSaida"])]
    df["incidePisCofins"] = df["pisCstSaida"].apply(
        lambda x: "true" if _cst_is_1(x) else "false")
    df["cofinsAliquotaReais"] = ""

    # separa inválidos (descrição sem letras/números ou sem código)
    mask_desc = df["descricao"].apply(_descricao_invalida)
    mask_cod = df["codigoProduto"].isna()
    mask_invalido = mask_desc | mask_cod

    df_invalidos = df[mask_invalido].copy()
    if not df_invalidos.empty:
        df_invalidos["motivo"] = [
            "codigoProduto ausente/não numérico" if bc else "descrição inválida"
            for bc in mask_cod[mask_invalido]]
    else:
        df_invalidos["motivo"] = pd.Series(dtype=str)

    df_validos = df[~mask_invalido].copy()
    return df_validos[schema.SHEETS["dados"]], df_invalidos
