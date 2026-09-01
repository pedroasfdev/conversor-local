# -*- coding: utf-8 -*-
"""
Leitura de planilhas com pandas/openpyxl e detecção automática.

Responsabilidades:
  - identificar o tipo do arquivo (.xlsx/.xlsm, .xls, .csv/.txt, .ods);
  - listar as abas de arquivos Excel/ODS;
  - detectar encoding e separador em CSV (com override manual);
  - inferir o tipo de cada coluna (texto / número / data) para o preview.

Regra importante de migração de ERP: código não é número. Ao converter
colunas de CSV, zeros à esquerda e sequências longas (EAN, CNPJ, CPF)
são preservados como texto — do contrário o merge por ID quebra.
"""
import io
import os
import re

import pandas as pd

from core.errors import ConversionError

EXT_KIND = {
    ".xlsx": "excel", ".xlsm": "excel",
    ".xls": "excel_legacy",
    ".ods": "ods",
    ".csv": "csv", ".txt": "csv", ".tsv": "csv",
}
ENGINE = {"excel": "openpyxl", "excel_legacy": "xlrd", "ods": "odf"}
MISSING_ENGINE = {
    "excel_legacy": "Arquivos .xls (Excel 97-2003) precisam do pacote xlrd: "
                    "pip install xlrd",
    "ods": "Arquivos .ods (LibreOffice) precisam do pacote odfpy: "
           "pip install odfpy",
    "excel": "Leitura de .xlsx precisa do openpyxl: pip install openpyxl",
}

ENCODINGS = ["utf-8-sig", "utf-8", "cp1252", "latin1"]
SEPS = [";", ",", "\t", "|"]

_DATE_RE = re.compile(
    r"^\s*\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}([ T]\d{1,2}:\d{2}(:\d{2})?)?\s*$")
_MILHAR_RE = re.compile(r"^[+-]?\d{1,3}(\.\d{3})+$")


def kind_of(filename: str) -> str:
    ext = os.path.splitext(filename or "")[1].lower()
    kind = EXT_KIND.get(ext)
    if not kind:
        raise ConversionError(
            f"Extensão não suportada: '{ext or filename}'. "
            "Aceitos: .xlsx, .xlsm, .xls, .csv, .txt, .ods")
    return kind


# --------------------------------------------------------------------------- #
# Detecção (CSV)
# --------------------------------------------------------------------------- #
def detect_encoding(raw: bytes) -> str:
    """Primeiro encoding que decodifica o arquivo inteiro. latin1 nunca falha."""
    for enc in ENCODINGS:
        try:
            raw.decode(enc)
            return enc
        except UnicodeDecodeError:
            continue
    return "latin1"


def detect_sep(text: str) -> str:
    """Separador mais frequente e consistente nas primeiras linhas."""
    linhas = [ln for ln in text.splitlines()[:20] if ln.strip()][:10]
    if not linhas:
        return ","
    melhor, melhor_score = ",", -1.0
    for sep in SEPS:
        contagens = [ln.count(sep) for ln in linhas]
        if contagens[0] == 0:                 # não aparece no cabeçalho
            continue
        # consistência: todas as linhas com o mesmo número de separadores
        consistente = len(set(contagens)) == 1
        score = contagens[0] + (10 if consistente else 0)
        if score > melhor_score:
            melhor, melhor_score = sep, score
    return melhor


def list_sheets(raw: bytes, kind: str) -> list:
    """Nomes das abas. CSV não tem aba."""
    if kind == "csv":
        return []
    try:
        with pd.ExcelFile(io.BytesIO(raw), engine=ENGINE[kind]) as xls:
            return [str(s) for s in xls.sheet_names]
    except ImportError as e:
        raise ConversionError(MISSING_ENGINE.get(kind, str(e))) from e
    except Exception as e:  # noqa: BLE001
        raise ConversionError(f"Não foi possível abrir o arquivo: {e}") from e


# --------------------------------------------------------------------------- #
# Conversão de tipos (só CSV — Excel/ODS já trazem tipos do próprio arquivo)
# --------------------------------------------------------------------------- #
def _coerce_numeric(s: pd.Series) -> pd.Series | None:
    """
    Converte a coluna para número apenas se for seguro. Devolve None quando
    a coluna deve continuar como texto (é o caso de todo tipo de código).
    """
    vals = s.astype("string").str.strip()
    vals = vals[vals.notna() & (vals != "")]
    if vals.empty:
        return None
    if vals.str.match(r"^0\d").any():          # zero à esquerda = código
        return None
    if vals.str.match(r"^\d{16,}$").any():     # longo demais p/ float exato
        return None

    limpo = vals
    if vals.str.contains(",", regex=False).any():        # pt-BR: 1.234,56
        limpo = vals.str.replace(".", "", regex=False) \
                    .str.replace(",", ".", regex=False)
    elif vals.str.match(_MILHAR_RE).all():               # pt-BR: 1.234
        limpo = vals.str.replace(".", "", regex=False)

    if pd.to_numeric(limpo, errors="coerce").isna().any():
        return None

    todos = s.astype("string").str.strip()
    if vals.str.contains(",", regex=False).any():
        todos = todos.str.replace(".", "", regex=False) \
                     .str.replace(",", ".", regex=False)
    elif vals.str.match(_MILHAR_RE).all():
        todos = todos.str.replace(".", "", regex=False)
    return pd.to_numeric(todos.replace("", None), errors="coerce")


def _coerce_csv_types(df: pd.DataFrame) -> pd.DataFrame:
    for col in df.columns:
        conv = _coerce_numeric(df[col])
        if conv is not None:
            df[col] = conv
    return df


def _restore_excel_types(df: pd.DataFrame) -> pd.DataFrame:
    """
    Devolve a cada coluna o tipo que a célula tinha no arquivo.

    O read_excel é feito com dtype=object porque, na inferência padrão, o
    pandas transforma a célula de TEXTO '0099991' no inteiro 99991 — os
    zeros à esquerda somem e o código nunca mais casa no merge. Com
    dtype=object o valor chega como o openpyxl leu, e aqui só é convertido
    o que já era número/data/booleano na planilha.
    """
    for col in df.columns:
        s = df[col]
        kind = pd.api.types.infer_dtype(s, skipna=True)
        if kind in ("integer", "floating", "decimal", "mixed-integer-float"):
            df[col] = pd.to_numeric(s, errors="coerce")
        elif kind in ("datetime", "datetime64", "date"):
            df[col] = pd.to_datetime(s, errors="coerce")
        elif kind == "boolean":
            df[col] = s.astype("boolean")
        elif kind == "string":
            df[col] = s.astype("string")
    return df


def infer_type(s: pd.Series) -> str:
    """Rótulo de tipo para o preview: número, data, booleano ou texto."""
    if pd.api.types.is_bool_dtype(s):
        return "booleano"
    if pd.api.types.is_datetime64_any_dtype(s):
        return "data"
    if pd.api.types.is_numeric_dtype(s):
        return "número"
    amostra = s.astype("string").str.strip()
    amostra = amostra[amostra.notna() & (amostra != "")].head(200)
    if not amostra.empty and amostra.str.match(_DATE_RE).all():
        return "data"
    return "texto"


def blank_mask(s: pd.Series) -> pd.Series:
    """Nulo de verdade ou string vazia/só espaços — ambos contam como vazio."""
    if pd.api.types.is_numeric_dtype(s) or \
            pd.api.types.is_datetime64_any_dtype(s):
        return s.isna()
    return s.isna() | (s.astype("string").str.strip() == "")


def build_profile(df: pd.DataFrame) -> list:
    """Nome, tipo inferido, vazios e distintos por coluna."""
    total = len(df)
    perfil = []
    for col in df.columns:
        s = df[col]
        vazios = int(blank_mask(s).sum())
        perfil.append({
            "name": str(col),
            "type": infer_type(s),
            "nulls": vazios,
            "null_pct": round(vazios * 100.0 / total, 1) if total else 0.0,
            "distinct": int(s.nunique(dropna=True)),
        })
    return perfil


# --------------------------------------------------------------------------- #
# Leitura
# --------------------------------------------------------------------------- #
def load(raw: bytes, filename: str, sheet: str = "", sep: str = "",
         encoding: str = "") -> dict:
    """
    Carrega o arquivo em DataFrame.

    sheet/sep/encoding vazios = detecção automática; preenchidos = override
    manual (quando a detecção erra).

    Retorna {"df", "kind", "sheets", "sheet", "sep", "encoding"}.
    """
    kind = kind_of(filename)
    if kind == "csv":
        enc = encoding or detect_encoding(raw)
        try:
            texto = raw.decode(enc)
        except (UnicodeDecodeError, LookupError) as e:
            raise ConversionError(
                f"Falha ao decodificar o CSV com encoding '{enc}': {e}") from e
        usado_sep = sep or detect_sep(texto)
        try:
            df = pd.read_csv(io.StringIO(texto), sep=usado_sep, dtype=str,
                             keep_default_na=False, na_values=[""],
                             engine="python")
        except Exception as e:  # noqa: BLE001
            raise ConversionError(f"Falha ao ler o CSV: {e}") from e
        df = _coerce_csv_types(df)
        return {"df": df, "kind": kind, "sheets": [], "sheet": "",
                "sep": usado_sep, "encoding": enc}

    abas = list_sheets(raw, kind)
    aba = sheet if sheet in abas else (abas[0] if abas else 0)
    try:
        df = pd.read_excel(io.BytesIO(raw), sheet_name=aba,
                           engine=ENGINE[kind], dtype=object)
    except ImportError as e:
        raise ConversionError(MISSING_ENGINE.get(kind, str(e))) from e
    except Exception as e:  # noqa: BLE001
        raise ConversionError(f"Falha ao ler a planilha: {e}") from e
    df = _restore_excel_types(df)
    return {"df": df, "kind": kind, "sheets": abas, "sheet": str(aba),
            "sep": "", "encoding": ""}


# --------------------------------------------------------------------------- #
# Formatação para o frontend (JSON não aceita NaN)
# --------------------------------------------------------------------------- #
def cell_str(v) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    try:
        if pd.isna(v):
            return ""
    except (TypeError, ValueError):
        pass
    if isinstance(v, pd.Timestamp):
        if v.hour or v.minute or v.second:
            return v.strftime("%d/%m/%Y %H:%M:%S")
        return v.strftime("%d/%m/%Y")
    if isinstance(v, float) and v.is_integer() and abs(v) < 1e15:
        return str(int(v))
    return str(v)


def rows_page(df: pd.DataFrame, offset: int, limit: int) -> list:
    """Fatia paginada já convertida em strings — o DataFrame nunca vai inteiro."""
    fatia = df.iloc[offset:offset + limit]
    cols = [str(c) for c in df.columns]
    return [dict(zip(cols, (cell_str(v) for v in rec)))
            for rec in fatia.itertuples(index=False, name=None)]
