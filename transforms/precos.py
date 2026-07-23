# -*- coding: utf-8 -*-
"""Aba `precos`: formatação decimal 0000,00 e política de estoque negativo."""
import pandas as pd

from core import schema
from core.config import RunConfig
from transforms import common as c


def transform_precos(df: pd.DataFrame, config: RunConfig) -> pd.DataFrame:
    df = schema.canonicalize_columns(df.copy())

    df["codigoProduto"] = pd.to_numeric(df["codigoProduto"],
                                        errors="coerce").astype("Int64")

    # multi-loja: respeita a coluna quando o extractor trouxe várias lojas
    if "numeroDaLoja" in df.columns and df["numeroDaLoja"].nunique() > 1:
        df["numeroDaLoja"] = pd.to_numeric(df["numeroDaLoja"],
                                           errors="coerce").astype("Int64")
    else:
        df["numeroDaLoja"] = config.numero_loja

    for colname in ("valorVendaVarejo", "valorCusto", "valorPmz"):
        serie = df[colname] if colname in df.columns else pd.Series(
            0, index=df.index)
        df[colname] = serie.apply(lambda v: c.format_decimal(v, "0,00"))

    def _estoque(v):
        try:
            num = float(str(v).replace(",", "."))
        except (ValueError, TypeError):
            num = 0.0
        if not config.todos_estoques and num < 0:
            num = 0.0  # zera estoque negativo (padrão)
        return f"{num:.2f}".replace(".", ",")

    serie_estoque = df["estoque"] if "estoque" in df.columns else pd.Series(
        0, index=df.index)
    df["estoque"] = serie_estoque.apply(_estoque)

    return df[schema.SHEETS["precos"]].reset_index(drop=True)
