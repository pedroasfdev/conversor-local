# -*- coding: utf-8 -*-
"""
Gerador de rascunho de SELECT ... AS <destino> por heurística de sinônimos.
"""
from core import schema
from core.db import norm_ident
from erps.synonyms import SYNONYMS


def _quote_simple(ident: str) -> str:
    return ident if ident.isidentifier() else f'"{ident}"'


def _strip_last_comma(body: str) -> str:
    lines = body.split("\n")
    for i in range(len(lines) - 1, -1, -1):
        if not lines[i].strip():
            continue
        code, sep, comment = lines[i].partition("--")
        code = code.rstrip()
        if code.endswith(","):
            code = code[:-1]
        lines[i] = code + (("  " + sep + comment) if sep else "")
        break
    return "\n".join(lines)


def suggest_select(sheet: str, source_columns: list[str], table: str = "t",
                   schema_name: str | None = None) -> dict:
    """Monta um rascunho de SELECT casando colunas da origem com o destino."""
    if sheet in ("clientes", "fornecedores"):   # mesmo layout
        target_cols = schema.CLIENTES_COLUMNS
        required = set(schema.CLIENTES_REQUIRED)
    else:
        target_cols = schema.SHEETS.get(sheet, [])
        required = set(schema.REQUIRED.get(sheet, []))

    norm_map = {}
    for sc in source_columns:
        norm_map.setdefault(norm_ident(sc), sc)

    lines, matched = [], {}
    for tgt in target_cols:
        src = norm_map.get(norm_ident(tgt))
        if not src:
            for syn in SYNONYMS.get(tgt, []):
                if syn in norm_map:
                    src = norm_map[syn]
                    break
        if src:
            matched[tgt] = src
            expr = _quote_simple(src)
            if tgt in schema.UPPER_COLUMNS:
                expr = f"UPPER({expr})"
            lines.append(f"    {expr} AS {tgt},")
        else:
            default = schema.DEFAULTS.get(tgt)
            if default is not None:
                ph = f"'{default}'" if isinstance(default, str) else str(default)
            else:
                ph = "NULL" if tgt not in required else "''"
            tag = ("  -- AJUSTAR (obrigatória)" if tgt in required
                   else "  -- ajustar/opcional")
            lines.append(f"    {ph} AS {tgt},{tag}")

    body = _strip_last_comma("\n".join(lines))
    src_tbl = f"{schema_name}.{table}" if schema_name else table
    return {
        "ok": True,
        "sql": f"SELECT\n{body}\nFROM {src_tbl}",
        "matched": matched,
        "unmatched": [c for c in target_cols if c not in matched],
    }
