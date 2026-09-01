# -*- coding: utf-8 -*-
"""
Substituição em massa por ID (merge de duas planilhas).

Planilha A (alvo) é atualizada com valores vindos da planilha B
(referência), casando pelo ID. Cada regra diz "coluna X em A recebe o
valor da coluna Y em B".

Linha de A cujo ID não existe em B mantém o valor original — nunca é
esvaziada — e entra no relatório de não encontrados.

Tudo vetorizado (reindex sobre índice único), sem laço linha a linha:
aguenta dezenas de milhares de linhas.
"""
import pandas as pd

from planilhas import loader, writeback
from planilhas.operations import (InputSpec, Operation, OperationContext,
                                  OperationResult, OutputFile, register)

PREVIEW_MAX = 200        # linhas de prévia de mudanças devolvidas ao browser
DUP_PREVIEW = 20         # IDs duplicados listados no aviso


# --------------------------------------------------------------------------- #
# Normalização de chave
# --------------------------------------------------------------------------- #
def _as_text(s: pd.Series) -> pd.Series:
    """
    Série como texto, sem o '.0' que o pandas põe em float inteiro — senão
    o ID 123 de uma planilha nunca casaria com o '123' da outra.
    """
    if pd.api.types.is_datetime64_any_dtype(s):
        return s.dt.strftime("%Y-%m-%d %H:%M:%S").astype("string")
    if pd.api.types.is_float_dtype(s):
        out = s.astype("string")
        inteiros = s.notna() & (s % 1 == 0)
        if inteiros.any():
            out[inteiros] = s[inteiros].astype("Int64").astype("string")
        return out
    return s.astype("string")


def _key(s: pd.Series, trim: bool, case_insensitive: bool) -> pd.Series:
    """Chave de comparação. Vazio vira NA para nunca casar com outro vazio."""
    k = _as_text(s)
    k = k.str.strip() if trim else k
    if case_insensitive:
        k = k.str.upper()
    return k.mask(k.isna() | (k.str.strip() == ""), pd.NA)


def _comparable(s: pd.Series) -> pd.Series:
    """Forma textual usada só para detectar 'mudou ou não mudou'."""
    return _as_text(s).fillna("").str.strip()


# --------------------------------------------------------------------------- #
# Operação
# --------------------------------------------------------------------------- #
class ReplaceById(Operation):
    name = "substituir_por_id"
    label = "Substituição em massa por ID"
    description = ("Atualiza colunas da planilha A com valores da planilha B, "
                   "casando pelo ID. Linha sem correspondência mantém o valor "
                   "original e vai para o relatório de não encontrados.")

    inputs = [
        InputSpec("alvo", "Planilha A — a ser atualizada",
                  "É esta que será exportada com as alterações."),
        InputSpec("referencia", "Planilha B — referência",
                  "De onde vêm os valores novos."),
    ]

    fields = [
        {"key": "id_alvo", "type": "column", "dataset": "alvo",
         "label": "Coluna de ID em A", "required": True},
        {"key": "id_ref", "type": "column", "dataset": "referencia",
         "label": "Coluna de ID em B", "required": True},
        {"key": "trim", "type": "bool", "default": True,
         "label": "Ignorar espaços antes/depois do ID"},
        {"key": "case_insensitive", "type": "bool", "default": True,
         "label": "Ignorar maiúsculas/minúsculas no ID"},
        {"key": "regras", "type": "rules", "label": "Regras de substituição",
         "target": {"dataset": "alvo", "label": "Coluna em A (destino)"},
         "source": {"dataset": "referencia", "label": "Coluna em B (origem)"},
         "required": True},
    ]

    # ------------------------------------------------------------------ #
    def validate(self, ctx: OperationContext) -> list:
        erros = super().validate(ctx)
        if erros:
            return erros
        cols_a = ctx.datasets["alvo"].columns
        cols_b = ctx.datasets["referencia"].columns
        p = ctx.params

        if p.get("id_alvo") not in cols_a:
            erros.append("Escolha a coluna de ID da planilha A.")
        if p.get("id_ref") not in cols_b:
            erros.append("Escolha a coluna de ID da planilha B.")

        regras = [r for r in (p.get("regras") or [])
                  if r.get("target") or r.get("source")]
        if not regras:
            erros.append("Crie ao menos uma regra de substituição.")
        vistos = set()
        for i, r in enumerate(regras, 1):
            if r.get("target") not in cols_a:
                erros.append(f"Regra {i}: coluna de destino inexistente em A.")
            if r.get("source") not in cols_b:
                erros.append(f"Regra {i}: coluna de origem inexistente em B.")
            if r.get("target") in vistos:
                erros.append(f"Regra {i}: a coluna '{r.get('target')}' já é "
                             "destino de outra regra.")
            vistos.add(r.get("target"))
        return erros

    # ------------------------------------------------------------------ #
    def run(self, ctx: OperationContext) -> OperationResult:
        p = ctx.params
        ds_a, ds_b = ctx.datasets["alvo"], ctx.datasets["referencia"]
        df_a, df_b = ds_a.df.copy(), ds_b.df
        trim = bool(p.get("trim", True))
        ci = bool(p.get("case_insensitive", True))
        regras = [r for r in (p.get("regras") or []) if r.get("target")]

        ctx.log(f"Planilha A: {ds_a.filename} — {len(df_a)} linha(s).")
        ctx.log(f"Planilha B: {ds_b.filename} — {len(df_b)} linha(s).")
        ctx.log(f"{len(regras)} regra(s) de substituição.")

        # --- chaves ---------------------------------------------------- #
        ctx.log("Normalizando IDs...")
        key_a = _key(df_a[p["id_alvo"]], trim, ci)
        key_b = _key(df_b[p["id_ref"]], trim, ci)

        avisos = []
        vazios_a = int(key_a.isna().sum())
        vazios_b = int(key_b.isna().sum())
        if vazios_a:
            avisos.append(f"{vazios_a} linha(s) de A com ID vazio — não "
                          "recebem substituição.")
        if vazios_b:
            avisos.append(f"{vazios_b} linha(s) de B com ID vazio — ignoradas "
                          "na referência.")

        # --- duplicados na referência ---------------------------------- #
        ref = df_b.loc[key_b.notna()].copy()
        ref_key = key_b[key_b.notna()]
        dup_mask = ref_key.duplicated(keep=False)
        dups = sorted({str(v) for v in ref_key[dup_mask]})
        if dups:
            mostra = ", ".join(dups[:DUP_PREVIEW])
            resto = f" (+{len(dups) - DUP_PREVIEW})" if len(dups) > DUP_PREVIEW \
                else ""
            avisos.append(f"{len(dups)} ID(s) duplicado(s) na planilha de "
                          f"referência — foi usada a primeira ocorrência de "
                          f"cada: {mostra}{resto}")
            ctx.log(f"ATENÇÃO: {len(dups)} ID(s) duplicado(s) em B.")

        ref = ref.assign(__k=ref_key.to_numpy())
        ref = ref.drop_duplicates(subset="__k", keep="first").set_index("__k")

        # --- casamento ------------------------------------------------- #
        ctx.log("Casando IDs...")
        casou = key_a.notna() & key_a.isin(ref.index)
        casou = casou.fillna(False).astype(bool)
        n_casou = int(casou.sum())
        n_nao = int(len(df_a) - n_casou)
        ctx.log(f"{n_casou} linha(s) casaram, {n_nao} não casaram.")

        # --- aplicação das regras (vetorizado) ------------------------- #
        preview, celulas_alteradas = [], 0
        alteracoes = {}          # {coluna: (máscara, valores)} p/ o writeback
        linha_alterada = pd.Series(False, index=df_a.index)
        numero_linha = pd.Series(range(2, len(df_a) + 2), index=df_a.index)

        for i, regra in enumerate(regras, 1):
            alvo, origem = regra["target"], regra["source"]
            ctx.log(f"Regra {i}/{len(regras)}: A[{alvo}] ← B[{origem}]")

            novo = pd.Series(ref[origem].reindex(key_a).to_numpy(),
                             index=df_a.index)
            antigo = df_a[alvo]
            final = novo.where(casou, antigo)

            mudou = _comparable(antigo).ne(_comparable(final)) & casou
            celulas_alteradas += int(mudou.sum())
            linha_alterada |= mudou

            if mudou.any() and len(preview) < PREVIEW_MAX:
                idx = mudou[mudou].index[:PREVIEW_MAX - len(preview)]
                for ix in idx:
                    preview.append({
                        "linha": int(numero_linha[ix]),
                        "id": loader.cell_str(df_a.at[ix, p["id_alvo"]]),
                        "coluna": alvo,
                        "de": loader.cell_str(antigo[ix]),
                        "para": loader.cell_str(final[ix]),
                    })
            df_a[alvo] = final
            alteracoes[alvo] = (mudou.to_numpy(), final.to_numpy())

        n_linhas_alteradas = int(linha_alterada.sum())
        ctx.log(f"{celulas_alteradas} célula(s) alterada(s) em "
                f"{n_linhas_alteradas} linha(s).")

        # --- arquivos de saída ----------------------------------------- #
        ctx.log("Gerando planilha atualizada...")
        dados, ext, mime = writeback.build(ds_a, df_a, alteracoes, ctx.log)
        arquivos = [OutputFile(
            key="planilha",
            filename=_out_name(ds_a.filename, "atualizada", ext),
            mimetype=mime, data=dados,
            label=f"Planilha atualizada (.{ext})")]

        if n_nao:
            ctx.log("Gerando relatório de IDs não encontrados (.csv)...")
            arquivos.append(OutputFile(
                key="nao_encontrados",
                filename=_out_name(ds_a.filename, "nao_encontrados", "csv"),
                mimetype="text/csv",
                data=_report_csv(df_a, p["id_alvo"], key_a, casou,
                                 numero_linha),
                label="IDs não encontrados (.csv)"))

        stats = [
            {"label": "linhas em A", "value": len(df_a)},
            {"label": "casaram", "value": n_casou, "tone": "ok"},
            {"label": "não casaram", "value": n_nao,
             "tone": "warn" if n_nao else "ok"},
            {"label": "linhas alteradas", "value": n_linhas_alteradas},
            {"label": "células alteradas", "value": celulas_alteradas},
            {"label": "IDs duplicados em B", "value": len(dups),
             "tone": "warn" if dups else "ok"},
        ]
        return OperationResult(
            stats=stats, warnings=avisos, changes=preview,
            changes_total=celulas_alteradas, files=arquivos,
            history={
                "arquivo_alvo": ds_a.filename,
                "arquivo_ref": ds_b.filename,
                "linhas_total": len(df_a),
                "linhas_casadas": n_casou,
                "linhas_sem_match": n_nao,
                "linhas_alteradas": n_linhas_alteradas,
                "celulas_alteradas": celulas_alteradas,
                "detalhes": {"regras": [{"de": r["source"], "para": r["target"]}
                                        for r in regras],
                             "ids_duplicados": len(dups)},
            })


# --------------------------------------------------------------------------- #
# Saída
# --------------------------------------------------------------------------- #
def _out_name(origem: str, sufixo: str, ext: str) -> str:
    base = (origem or "planilha").rsplit(".", 1)[0][:60]
    return f"{base}_{sufixo}.{ext}"


def _report_csv(df: pd.DataFrame, id_col: str, key: pd.Series,
                casou: pd.Series, numero_linha: pd.Series) -> bytes:
    faltantes = ~casou
    rel = pd.DataFrame({
        "linha_planilha": numero_linha[faltantes],
        "id": df.loc[faltantes, id_col],
        "motivo": ["ID vazio" if pd.isna(k) else "não encontrado na referência"
                   for k in key[faltantes]],
    })
    # BOM para o Excel abrir com acentuação correta
    return rel.to_csv(index=False, sep=";").encode("utf-8-sig")


register(ReplaceById())
