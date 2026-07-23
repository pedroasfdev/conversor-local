# -*- coding: utf-8 -*-
"""
Remap de PESÁVEIS -> EAN (pós-processamento opcional, qualquer ERP).

Produto de balança usa o código de barras curto como código no PDV. Regras,
em prioridade:
1. Pesável (tipoPesoVariavel=true OU vendaFracionada=true) com eanTributavel
   curto (< 6 dígitos) e diferente do código -> o código interno vira o EAN.
2. Produto normal sem conflito -> mantém o código.
3. Produto normal cujo código colide com um EAN assumido por um pesável
   -> recebe MAX(códigos)+N sequencial.

Aplica em codigoProduto (todas as abas) e idConcentrador (dados); reconstrói
a agrupamentoEan (EAN sintético acompanha o código novo, dedup, principal
recalculado). Retorna o DataFrame da aba `codigosAlterados`.
"""
import pandas as pd

from core import schema


def _as_int(x):
    try:
        return int(str(x).strip())
    except (ValueError, TypeError):
        return None


def _is_pesavel(row) -> bool:
    return (str(row.get("tipoPesoVariavel", "")).lower() == "true"
            or str(row.get("vendaFracionada", "")).lower() == "true")


def compute_remap(df_dados: pd.DataFrame) -> dict:
    """{codigoAntigo(int): codigoNovo(int)} conforme as regras acima."""
    rows = df_dados.to_dict("records")
    internal = [c for c in (_as_int(r.get("codigoProduto")) for r in rows)
                if c is not None]
    if not internal:
        return {}
    maxcode = max(internal)
    internal_set = set(internal)

    moves, desired = {}, set()
    for r in rows:
        cod = _as_int(r.get("codigoProduto"))
        ean_s = str(r.get("eanTributavel") or "").strip()
        ean = _as_int(ean_s)
        if cod is None or ean is None:
            continue
        if (_is_pesavel(r) and 0 < len(ean_s) < schema.EAN_CURTO_MAX
                and ean != cod):
            if ean in desired:      # dois pesáveis no mesmo EAN: 1º ganha
                continue
            desired.add(ean)
            moves[cod] = ean

    mover_targets = set(moves.values())
    remap = dict(moves)
    assigned = set()
    nxt = maxcode + 1
    for cod in sorted(internal_set):
        # produto que NÃO se move mas cujo código foi tomado por um pesável
        if cod in mover_targets and cod not in moves:
            while nxt in internal_set or nxt in mover_targets or nxt in assigned:
                nxt += 1
            remap[cod] = nxt
            assigned.add(nxt)
            nxt += 1
    return remap


def _rebuild_agrupamento(df: pd.DataFrame, remap: dict) -> pd.DataFrame:
    """Reconstrói a agrupamentoEan apenas para os produtos remapeados."""
    rows = df.to_dict("records")
    rest, affected = [], {}
    for r in rows:
        old = _as_int(r.get("codigoProduto"))
        if old is None or old not in remap:
            rest.append(r)
            continue
        new = remap[old]
        ean = str(r.get("ean") or "").strip()
        if _as_int(ean) == old:   # EAN sintético acompanha o código novo
            ean = str(new)
        bucket = affected.setdefault(new, {})
        if ean and ean not in bucket:
            bucket[ean] = {"fator": r.get("fator"),
                           "precoVenda": r.get("precoVenda")}

    rebuilt = []
    for new, eans in affected.items():
        principal = max(eans, key=lambda e: int(e) if e.isdigit() else -1)
        for ean, meta in eans.items():
            rebuilt.append({
                "codigoProduto": new,
                "ean": ean,
                "principal": "true" if ean == principal else "false",
                "fator": meta["fator"],
                "precoVenda": meta["precoVenda"],
            })
    return pd.DataFrame(rest + rebuilt,
                        columns=schema.SHEETS["agrupamentoEan"])


def apply_remap(frames: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Aplica o remap in-place em `frames` (dict aba->DataFrame).
    Retorna o DataFrame `codigosAlterados` (vazio quando nada mudou)."""
    remap = compute_remap(frames["dados"])
    if not remap:
        return pd.DataFrame(columns=schema.COLS_ALTERADOS)

    # descrição para a aba de alterados (antes de trocar os códigos)
    desc = {}
    for _, r in frames["dados"].iterrows():
        cod = _as_int(r.get("codigoProduto"))
        if cod in remap:
            desc[cod] = r.get("descricao", "")

    def _swap(v):
        iv = _as_int(v)
        return remap[iv] if iv is not None and iv in remap else v

    for name, df in frames.items():
        if name == "agrupamentoEan":
            frames[name] = _rebuild_agrupamento(df, remap)
            continue
        for colname in ("codigoProduto", "idConcentrador"):
            if colname in df.columns:
                df[colname] = df[colname].apply(_swap)

    return pd.DataFrame(
        [{"codigoOriginal": old, "novoCodigoProduto": new,
          "descricao": desc.get(old, "")}
         for old, new in sorted(remap.items())],
        columns=schema.COLS_ALTERADOS)
