# -*- coding: utf-8 -*-
"""
Geração dos arquivos .xlsx — dirigida pelo core/schema.py.

- Planilha de PRODUTOS: 5 abas fixas + condicionais (codigosAlterados,
  itensInvalidos).
- Planilha de CLIENTES (separada): clientes + condicionais (autorizados,
  clientesInvalidos).
- _clean_illegal: remove caracteres de controle que o openpyxl rejeita
  (bug real de ERPs antigos).
- Estilos: cabeçalho colorido com destaque de obrigatórias, freeze panes.
"""
import io

import pandas as pd
from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from core import schema

_HEADER_FILL = PatternFill("solid", fgColor="206EA7")
_REQUIRED_FILL = PatternFill("solid", fgColor="2E8BC0")
_HEADER_FONT = Font(bold=True, color="FFFFFF")
_CENTER = Alignment(horizontal="center", vertical="center")
_THIN = Side(style="thin", color="BBBBBB")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)


def _clean_illegal(v):
    if isinstance(v, str):
        return ILLEGAL_CHARACTERS_RE.sub("", v)
    return v


def _cell_value(v):
    """Normaliza NaN/None/pd.NA para célula vazia."""
    if v is None:
        return None
    if isinstance(v, float) and pd.isna(v):
        return None
    if v is pd.NA or (hasattr(pd, "isna") and not isinstance(v, (str, bytes))
                      and pd.api.types.is_scalar(v) and pd.isna(v)):
        return None
    return _clean_illegal(v)


def _reorder(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    """Ordem oficial; ausentes viram vazias; extras são descartadas."""
    df = df.copy()
    for col in cols:
        if col not in df.columns:
            df[col] = ""
    return df[cols]


def _write_header(ws, cols: list[str], required: set):
    for c_idx, col in enumerate(cols, start=1):
        cell = ws.cell(row=1, column=c_idx, value=col)
        cell.font = _HEADER_FONT
        cell.fill = _REQUIRED_FILL if col in required else _HEADER_FILL
        cell.alignment = _CENTER
        cell.border = _BORDER
        ws.column_dimensions[cell.column_letter].width = max(14, len(col) + 3)
    ws.freeze_panes = "A2"


def _write_sheet(ws, df: pd.DataFrame, cols: list[str],
                 required: set | None = None):
    """Escreve o DataFrame aplicando o formato de cada coluna via schema."""
    df = _reorder(df, cols)
    _write_header(ws, cols, required or set())

    text_idx = {i + 1 for i, col in enumerate(cols)
                if col in schema.TEXT_COLUMNS
                or col in schema.CLIENTES_TEXT_COLUMNS}
    genint_idx = {i + 1 for i, col in enumerate(cols)
                  if col in schema.GENERAL_INT_COLUMNS}

    for r_idx, row in enumerate(df.itertuples(index=False), start=2):
        for c_idx, value in enumerate(row, start=1):
            value = _cell_value(value)
            if c_idx in genint_idx and value is not None:
                # CST como inteiro (General, sem zero à esquerda)
                try:
                    f = float(str(value).replace(",", "."))
                    value = int(f) if f == int(f) else f
                except (ValueError, TypeError):
                    pass
            cell = ws.cell(row=r_idx, column=c_idx, value=value)
            cell.border = _BORDER
            if c_idx in text_idx:
                cell.number_format = "@"  # preserva zeros à esquerda


# --------------------------------------------------------------------------- #
# Planilha de PRODUTOS
# --------------------------------------------------------------------------- #
def build_produtos_workbook(
    frames: dict[str, pd.DataFrame],
    df_alterados: pd.DataFrame | None = None,
    df_itens_invalidos: pd.DataFrame | None = None,
) -> Workbook:
    """frames: {aba: DataFrame} com as 5 abas do layout."""
    wb = Workbook()
    wb.remove(wb.active)

    for sheet_name, cols in schema.SHEETS.items():
        ws = wb.create_sheet(title=sheet_name)
        _write_sheet(ws, frames.get(sheet_name, pd.DataFrame()), cols,
                     set(schema.REQUIRED.get(sheet_name, [])))

    if df_alterados is not None and not df_alterados.empty:
        ws = wb.create_sheet(title=schema.SHEET_ALTERADOS)
        _write_sheet(ws, df_alterados, schema.COLS_ALTERADOS)

    if df_itens_invalidos is not None and not df_itens_invalidos.empty:
        ws = wb.create_sheet(title=schema.SHEET_ITENS_INVALIDOS)
        _write_sheet(ws, df_itens_invalidos, schema.COLS_ITENS_INVALIDOS)

    return wb


# --------------------------------------------------------------------------- #
# Planilha de CLIENTES / FORNECEDORES (arquivo separado)
# --------------------------------------------------------------------------- #
def build_clientes_workbook(
    df_clientes: pd.DataFrame,
    df_autorizados: pd.DataFrame | None = None,
    df_invalidos: pd.DataFrame | None = None,
) -> Workbook:
    wb = Workbook()
    wb.remove(wb.active)

    ws = wb.create_sheet(title=schema.CLIENTES_SHEET_NAME)
    _write_sheet(ws, df_clientes, schema.CLIENTES_COLUMNS,
                 set(schema.CLIENTES_REQUIRED))

    if df_autorizados is not None and not df_autorizados.empty:
        ws = wb.create_sheet(title=schema.SHEET_AUTORIZADOS)
        _write_sheet(ws, df_autorizados, schema.COLS_AUTORIZADOS)

    if df_invalidos is not None and not df_invalidos.empty:
        ws = wb.create_sheet(title=schema.SHEET_CLIENTES_INVALIDOS)
        _write_sheet(ws, df_invalidos, schema.COLS_CLIENTES_INVALIDOS)

    return wb


def build_empty_template() -> bytes:
    wb = build_produtos_workbook({s: pd.DataFrame() for s in schema.SHEETS})
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()


def save_workbook(wb: Workbook, path: str) -> str:
    wb.save(path)
    return path
