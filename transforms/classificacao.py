# -*- coding: utf-8 -*-
"""Aba `classificacaoMercadologica`: CAIXA ALTA + fallback GERAL."""
import pandas as pd

from core import schema
from transforms import common as c


def transform_classificacao(df: pd.DataFrame) -> pd.DataFrame:
    df = schema.canonicalize_columns(df.copy())

    df["codigoProduto"] = pd.to_numeric(df["codigoProduto"],
                                        errors="coerce").astype("Int64")

    for colname in ("departamento", "categoria", "subcategoria",
                    "segmento", "subsegmento"):
        serie = df[colname] if colname in df.columns else pd.Series(
            "", index=df.index)
        df[colname] = serie.apply(c.clean_category)

    return df[schema.SHEETS["classificacaoMercadologica"]].reset_index(drop=True)
