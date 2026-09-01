# -*- coding: utf-8 -*-
"""
Gravação do resultado de volta no arquivo de origem.

A planilha baixada tem que ser o arquivo que o usuário enviou — com todas
as abas que ele tinha —, e não só a aba editada. Por isso, para .xlsx/.xlsm
o workbook original é aberto com openpyxl e apenas as células que mudaram
são reescritas: as outras abas, a formatação, as larguras e as fórmulas do
resto continuam intactas.

Fallbacks:
  .xls / .ods   openpyxl não abre; todas as abas são relidas com pandas e
                regravadas em .xlsx (a formatação se perde, as abas não).
  .csv          arquivo de aba única — vira um .xlsx novo.
"""
import io
import math
import re

import numpy as np
import pandas as pd
from openpyxl import load_workbook

from planilhas.loader import ENGINE

XLSX_MIME = ("application/vnd.openxmlformats-officedocument."
             "spreadsheetml.sheet")
XLSM_MIME = "application/vnd.ms-excel.sheet.macroEnabled.12"

_UNNAMED = re.compile(r"^Unnamed: \d+$")
_HEADER_SCAN = 25       # linhas iniciais varridas à procura do cabeçalho


# --------------------------------------------------------------------------- #
# Conversão de valor para algo que o openpyxl aceite
# --------------------------------------------------------------------------- #
def _py(v):
    if v is None:
        return None
    if isinstance(v, np.integer):
        return int(v)
    if isinstance(v, (np.floating, float)):
        f = float(v)
        return None if math.isnan(f) else f
    if isinstance(v, (np.bool_, bool)):
        return bool(v)
    if isinstance(v, pd.Timestamp):
        return None if pd.isna(v) else v.to_pydatetime()
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    return v


# --------------------------------------------------------------------------- #
# Localização do cabeçalho na aba original
# --------------------------------------------------------------------------- #
def _locate_header(ws, columns) -> tuple:
    """
    Linha e coluna onde começa o cabeçalho lido pelo pandas.

    Necessário porque a aba pode ter linhas ou colunas em branco antes da
    tabela — escrever no offset errado corromperia o arquivo. Devolve
    (None, None) quando não dá para ter certeza; aí o chamador usa o
    caminho seguro de regravar tudo.
    """
    alvo = ["" if _UNNAMED.match(str(c)) else str(c).strip() for c in columns]
    n = len(alvo)
    if not n:
        return None, None
    if not any(alvo):
        # Todas as colunas são "Unnamed: N": a aba não tem cabeçalho de
        # verdade (ex.: linha de título antes da tabela) e o pandas usou a
        # linha 1 como cabeçalho. Procurar seria chutar — a origem é fixa.
        return 1, 1
    limite = min(_HEADER_SCAN, ws.max_row or 1)
    for row in ws.iter_rows(min_row=1, max_row=limite):
        valores = ["" if c.value is None else str(c.value).strip() for c in row]
        for ini in range(0, max(1, len(valores) - n + 1)):
            if valores[ini:ini + n] == alvo:
                return row[0].row, ini + 1
    return None, None


# --------------------------------------------------------------------------- #
# Estratégias de gravação
# --------------------------------------------------------------------------- #
def _novo_xlsx(df: pd.DataFrame, sheet: str) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        df.to_excel(xw, sheet_name=(str(sheet)[:31] or "Planilha1"),
                    index=False)
    return buf.getvalue()


def _regravar_todas_as_abas(ds, df: pd.DataFrame, log) -> bytes:
    """Relê todas as abas com pandas e regrava, trocando só a aba editada."""
    log("Regravando o arquivo com todas as abas (formatação não preservada)...")
    todas = pd.read_excel(io.BytesIO(ds.raw), sheet_name=None,
                          engine=ENGINE.get(ds.kind), dtype=object)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        for nome, original in todas.items():
            saida = df if str(nome) == str(ds.sheet) else original
            saida.to_excel(xw, sheet_name=str(nome)[:31], index=False)
    return buf.getvalue()


def _atualizar_no_lugar(ds, df: pd.DataFrame, alteracoes: dict, log) -> bytes:
    """
    Abre o workbook original e reescreve só as células alteradas.
    Devolve None quando não é seguro (cabeçalho não localizado).
    """
    ext = ds.filename.rsplit(".", 1)[-1].lower()
    log("Abrindo o arquivo original para preservar as demais abas...")
    wb = load_workbook(io.BytesIO(ds.raw), keep_vba=(ext == "xlsm"))
    nome_aba = ds.sheet if ds.sheet in wb.sheetnames else wb.sheetnames[0]
    ws = wb[nome_aba]

    linha_cab, col_ini = _locate_header(ws, df.columns)
    if linha_cab is None:
        wb.close()
        return None

    posicao = {str(c): i for i, c in enumerate(df.columns)}
    escritas = 0
    for coluna, (mascara, valores) in alteracoes.items():
        idx_col = col_ini + posicao[str(coluna)]
        alvos = np.flatnonzero(np.asarray(mascara, dtype=bool))
        dados = np.asarray(valores, dtype=object)
        for i in alvos:
            ws.cell(row=linha_cab + 1 + int(i), column=idx_col,
                    value=_py(dados[i]))
            escritas += 1

    outras = [s for s in wb.sheetnames if s != nome_aba]
    log(f"{escritas} célula(s) reescrita(s) na aba '{nome_aba}'."
        + (f" Abas preservadas: {', '.join(outras)}." if outras else ""))
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


# --------------------------------------------------------------------------- #
# API
# --------------------------------------------------------------------------- #
def build(ds, df: pd.DataFrame, alteracoes: dict, log=lambda m: None) -> tuple:
    """
    Monta o arquivo de saída a partir do dataset de origem.

    alteracoes: {coluna: (máscara booleana, valores finais)} — só o que mudou.
    Retorna (bytes, extensão, mimetype).
    """
    if ds.kind == "csv" or not ds.raw:
        return _novo_xlsx(df, ds.sheet or "Planilha1"), "xlsx", XLSX_MIME

    if ds.kind == "excel":
        ext = ds.filename.rsplit(".", 1)[-1].lower()
        ext = ext if ext in ("xlsx", "xlsm") else "xlsx"
        try:
            data = _atualizar_no_lugar(ds, df, alteracoes, log)
        except Exception as e:  # noqa: BLE001
            log(f"Não foi possível editar o arquivo original ({e}); "
                "regravando todas as abas.")
            data = None
        if data is not None:
            return data, ext, (XLSM_MIME if ext == "xlsm" else XLSX_MIME)
        log("Cabeçalho não localizado na aba original — "
            "usando regravação completa.")

    return _regravar_todas_as_abas(ds, df, log), "xlsx", XLSX_MIME
