# -*- coding: utf-8 -*-
"""
Aba `agrupamentoEan`: deduplicação global de EAN + eleição do principal.

Regras (herdadas do pipeline em produção):
- EAN duplicado globalmente: mantém a ocorrência com principal=true, senão a 1ª.
- Produto SEM EAN externo (só o sintético, ean == codigoProduto): o interno
  é o principal.
- Produto COM EAN externo: o interno vira false; exatamente UM externo fica
  true (o que já veio marcado, senão o primeiro).
- precoVenda sai sempre vazio; fator inteiro (padrão 1).
"""
import pandas as pd

from core import schema
from transforms import common as c


def transform_eans(df: pd.DataFrame) -> pd.DataFrame:
    df = schema.canonicalize_columns(df.copy())

    df["codigoProduto"] = pd.to_numeric(df["codigoProduto"],
                                        errors="coerce").astype("Int64")
    df["ean"] = df["ean"].apply(c.only_digits)
    df = df[df["ean"].str.len() > 0]
    df["ean"] = pd.to_numeric(df["ean"], errors="coerce").astype("Int64")
    df = df.dropna(subset=["ean", "codigoProduto"])

    if "principal" not in df.columns:
        df["principal"] = "false"
    df["principal"] = df["principal"].apply(
        lambda x: c.normalize_bool(x, "false"))

    # dedup global de EAN: prioridade principal=true, depois 1ª ocorrência
    df["_prio"] = (df["principal"] != "true").astype(int)
    df = (df.sort_values(["_prio", "codigoProduto"], kind="stable")
            .drop_duplicates(subset=["ean"], keep="first"))

    # eleição do principal por produto (vetorizado):
    # rank 0 = externo já marcado true; 1 = externo; 2 = interno true; 3 = interno
    is_ext = df["ean"] != df["codigoProduto"]
    was_true = df["principal"] == "true"
    df["_rank"] = (~is_ext).astype(int) * 2 + (~was_true).astype(int)
    df = df.sort_values(["codigoProduto", "_rank"], kind="stable")
    chosen = df.groupby("codigoProduto", sort=False).head(1).index
    df["principal"] = "false"
    df.loc[chosen, "principal"] = "true"
    df = df.drop(columns=["_prio", "_rank"])

    df["fator"] = c.to_int_capped(
        df["fator"] if "fator" in df.columns else pd.Series(1, index=df.index),
        default=schema.DEFAULTS["fator"], cap=9999)
    df["precoVenda"] = ""

    return df[schema.SHEETS["agrupamentoEan"]].reset_index(drop=True)
