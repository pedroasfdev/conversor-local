# -*- coding: utf-8 -*-
"""
Helpers de normalização — FONTE ÚNICA, dirigidos pelo core/schema.py.
(No projeto antigo essas funções existiam em 3+ cópias com defaults
divergentes; aqui existem uma vez.)
"""
import re

import pandas as pd
from unidecode import unidecode

from core import schema

_EMPTY_TOKENS = ("", "none", "nan", "nat", "<na>", "null")


def is_empty(value) -> bool:
    if value is None:
        return True
    return str(value).strip().lower() in _EMPTY_TOKENS


def safe_str(value) -> str:
    if value is None:
        return ""
    s = str(value).strip()
    return "" if s.lower() in _EMPTY_TOKENS else s


def only_digits(value) -> str:
    return re.sub(r"\D", "", safe_str(value))


def clean_text(text, max_len: int | None = None) -> str:
    """Remove acentos, CAIXA ALTA, mantém só os caracteres permitidos pelo
    validador NovoAvanço (schema.DESC_ALLOWED_RE). ',' -> '.', '&' removido."""
    s = safe_str(text)
    s = unidecode(s).upper()
    s = re.sub(schema.DESC_ALLOWED_RE, "", s)
    s = s.replace(",", ".").replace("&", "").strip()
    return s[:max_len] if max_len else s


def clean_category(text) -> str:
    """CAIXA ALTA, só letras/espaço/'/'. GERAL quando vazio.
    Alinhado ao regex do validador: ^[A-Z]+(?:[ /][A-Z]+)*$"""
    s = safe_str(text)
    if not s:
        return "GERAL"
    s = unidecode(s).upper()
    s = re.sub(r"[^A-Z /]", "", s)
    s = re.sub(r"[ /]+", " ", s).strip()
    return s or "GERAL"


_BOOL_MAP = {
    "1": "true", "true": "true", "t": "true", "s": "true", "sim": "true",
    "yes": "true", "y": "true",
    "0": "false", "false": "false", "f": "false", "n": "false",
    "nao": "false", "não": "false", "no": "false",
}


def normalize_bool(value, default: str = "false") -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    s = safe_str(value).lower()
    return _BOOL_MAP.get(s, default)


def format_decimal(value, default: str = "") -> str:
    """Número no padrão '0000,00'. `default` quando não numérico/vazio."""
    s = safe_str(value)
    if not s:
        return default
    try:
        num = float(s.replace(",", "."))
        return f"{num:.2f}".replace(".", ",")
    except (ValueError, TypeError):
        return default


def fmt_ncm(x) -> str:
    """NCM: 8 dígitos (zero-padded), vazio quando não houver."""
    d = only_digits(x)
    return d.zfill(schema.NCM_LEN)[:schema.NCM_LEN] if d else ""


def fmt_cest(x) -> str:
    """CEST: 7 dígitos ou vazio. '0' é inválido -> vazio."""
    d = only_digits(x)
    if not d or int(d) == 0:
        return ""
    return d.zfill(schema.CEST_LEN)[:schema.CEST_LEN]


def fmt_anp(x) -> str:
    """Código ANP: 9 dígitos ou vazio."""
    d = only_digits(x)
    return d[:schema.ANP_LEN] if d else ""


def fmt_unidade(x) -> str:
    """Unidade: 2 letras CAIXA ALTA, fallback UN."""
    s = safe_str(x)
    if not s:
        return "UN"
    letters = re.sub(r"[^A-Z]", "", unidecode(s).upper())
    return letters[:2] if len(letters) >= 2 else "UN"


def to_int_capped(series: pd.Series, default: int = 1,
                  cap: int = schema.FATOR_MAX) -> pd.Series:
    """Série -> inteiro com default e teto (fatores de conversão)."""
    return (pd.to_numeric(series, errors="coerce").fillna(default)
            .apply(lambda x: min(int(round(float(x))), cap)))


_ISO_DATE_RE = re.compile(r"^\d{4}-\d{1,2}-\d{1,2}([ T].*)?$")


def format_date(value) -> str:
    """Data -> DD/MM/YYYY (texto), vazio quando inválida.

    Objetos de data são usados direto. Texto ISO (YYYY-MM-DD...) é lido como
    ano-mês-dia; qualquer outro texto é lido no padrão brasileiro, com o DIA
    primeiro ('05/03/1980' = 5 de março, nunca 3 de maio).
    """
    if hasattr(value, "strftime") and not (
            isinstance(value, pd.Timestamp) and pd.isna(value)):
        try:
            return value.strftime("%d/%m/%Y")
        except Exception:
            return ""
    s = safe_str(value)
    if not s:
        return ""
    try:
        if _ISO_DATE_RE.match(s):
            dia = re.split(r"[ T]", s, maxsplit=1)[0]
            dt = pd.to_datetime(dia, errors="coerce", format="%Y-%m-%d")
        else:
            dt = pd.to_datetime(s, errors="coerce", dayfirst=True)
        return "" if pd.isna(dt) else dt.strftime("%d/%m/%Y")
    except Exception:
        return ""
