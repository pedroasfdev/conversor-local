# -*- coding: utf-8 -*-
"""
Aba `dadosFiscaisEstaduais`: regras de CST/alíquota do NovoAvanço.

- CST 10/70 -> 60 (ST)
- CST 40/41/60 -> alíquotas zeradas
- estadoId da origem quando houver; senão do RunConfig
"""
import pandas as pd

from core import schema
from core.config import RunConfig
from transforms import common as c


def transform_fiscais(df: pd.DataFrame, config: RunConfig) -> pd.DataFrame:
    df = schema.canonicalize_columns(df.copy())
    n = len(df)

    def col(name, default=""):
        return df[name] if name in df.columns else pd.Series(
            [default] * n, index=df.index)

    # loja: multi-loja quando o extractor trouxe várias
    if "loja" in df.columns and df["loja"].nunique() > 1:
        df["loja"] = pd.to_numeric(df["loja"], errors="coerce").astype("Int64")
    else:
        df["loja"] = config.numero_loja

    df["codigoProduto"] = pd.to_numeric(df["codigoProduto"],
                                        errors="coerce").astype("Int64")

    # estadoId: mantém o da origem quando presente/preenchido
    estado = col("estadoId").apply(lambda x: c.safe_str(x).upper()[:2])
    df["estadoId"] = estado.where(estado != "", config.estado_id)

    df["tributacao"] = col("tributacao").apply(c.safe_str)

    # cstIcms — 2 dígitos; 10/70 viram 60 (ST)
    def _cst(x):
        s = c.safe_str(x)
        if not s:
            return ""
        try:
            s = str(int(float(s.replace(",", ".")))).zfill(2)
        except (ValueError, TypeError):
            return s
        return "60" if s in schema.CST_ST_PARA_60 else s

    df["cstIcms"] = col("cstIcms").apply(_cst)

    # alíquotas — zeradas para CST 40/41/60; vazias quando a origem não informa
    # (ex.: Simples Nacional, em que o CSOSN dispensa alíquota de ICMS)
    zera = df["cstIcms"].isin(schema.CST_ZERA_ALIQUOTA)
    for colname in ("aliquotaOriginal", "aliquotaEfetiva"):
        vals = col(colname).apply(lambda v: c.format_decimal(v, ""))
        df[colname] = vals.mask(zera, "0,00")

    for colname in ("reducao", "aliquotaIBPTFederal", "aliquotaIBPTEstadual",
                    "aliquotaFCPICMS", "aliquotaDesoneracao"):
        df[colname] = col(colname).apply(
            lambda v: c.format_decimal(v, "") if c.safe_str(v) else "")

    df["aliquotaADRem"] = col("aliquotaADRem").apply(
        lambda v: c.format_decimal(v, "") if c.safe_str(v) else "")
    df["codigoBeneficioFiscal"] = col("codigoBeneficioFiscal").apply(
        lambda v: c.safe_str(v)[:10])
    df["codigoAnp"] = col("codigoAnp").apply(c.fmt_anp)
    df["pesoKg"] = pd.to_numeric(col("pesoKg", None), errors="coerce").apply(
        lambda x: str(x).replace(".", ",") if pd.notna(x) else "")
    df["codigoMotivoDesoneracao"] = col("codigoMotivoDesoneracao").apply(
        lambda v: c.safe_str(v)[:2])

    return df[schema.SHEETS["dadosFiscaisEstaduais"]].reset_index(drop=True)
