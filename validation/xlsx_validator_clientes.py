from io import BytesIO
from openpyxl import load_workbook
import re

# ---------------------------------------------------------
# Helpers básicos
# ---------------------------------------------------------


def _to_str(v):
    if v is None:
        return ""
    return str(v).strip()


def _is_int_str(v: str) -> bool:
    return v.isdigit()


def _add_error(errors, sheet, row, column, message, code=None):
    errors.append({
        "sheet": sheet,
        "row": row,
        "column": column,
        "code": code or "VALIDATION_ERROR",
        "message": message,
    })


def col_index(headers, col_name):
    try:
        return headers.index(col_name)
    except ValueError:
        return None


def col_any(headers, *names):
    for name in names:
        idx = col_index(headers, name)
        if idx is not None:
            return idx
    return None


def _validar_cpf(cpf: str) -> bool:
    d = re.sub(r'\D', '', cpf)
    if len(d) != 11 or d == d[0] * 11:
        return False
    soma = sum(int(d[i]) * (10 - i) for i in range(9))
    r = (soma * 10) % 11
    if r == 10:
        r = 0
    if r != int(d[9]):
        return False
    soma = sum(int(d[i]) * (11 - i) for i in range(10))
    r = (soma * 10) % 11
    if r == 10:
        r = 0
    return r == int(d[10])


def _validar_cnpj(cnpj: str) -> bool:
    d = re.sub(r'\D', '', cnpj)
    if len(d) != 14 or d == d[0] * 14:
        return False
    pesos = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    soma = sum(int(d[i]) * pesos[i] for i in range(12))
    r = soma % 11
    d1 = 0 if r < 2 else 11 - r
    if d1 != int(d[12]):
        return False
    pesos = [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    soma = sum(int(d[i]) * pesos[i] for i in range(13))
    r = soma % 11
    d2 = 0 if r < 2 else 11 - r
    return d2 == int(d[13])


# ---------------------------------------------------------
# Função principal
# ---------------------------------------------------------


def validate_workbook_clientes(file_obj):
    """
    Valida o arquivo .xlsx de clientes no padrão NovoAvanço.
    Retorna dicionário com ok/summary/errors.
    """
    if isinstance(file_obj, (str, bytes)):
        data = file_obj if isinstance(file_obj, bytes) else open(file_obj, "rb").read()
    else:
        data = file_obj.read()
    wb = load_workbook(filename=BytesIO(data), data_only=True)

    errors = []
    summary = {"sheets": {}, "totalErrors": 0, "totalClientes": 0}

    # Aba clientes obrigatória
    if "clientes" not in wb.sheetnames:
        _add_error(errors, "clientes", None, None,
                   "Aba obrigatória 'clientes' não encontrada.", code="SHEET_MISSING")
        summary["totalErrors"] = len(errors)
        return {"ok": False, "summary": summary, "errors": errors}

    ws_clientes = wb["clientes"]
    ws_autorizados = wb["autorizados"] if "autorizados" in wb.sheetnames else None

    def get_headers(ws):
        first_row = next(ws.iter_rows(min_row=1, max_row=1))
        return [_to_str(c.value) for c in first_row]

    headers_cli = get_headers(ws_clientes)

    idx_cli = {
        "codigoCliente":    col_index(headers_cli, "codigoCliente"),
        "tipoPessoa":       col_index(headers_cli, "tipoPessoa"),
        "cpfCnpj":          col_index(headers_cli, "cpfCnpj"),
        "regime":           col_index(headers_cli, "regime"),
        "ie":               col_index(headers_cli, "ie"),
        "nomeRazaoSocial":  col_index(headers_cli, "nomeRazaoSocial"),
        "nome":             col_index(headers_cli, "nome"),
        "bloqueado":        col_index(headers_cli, "bloqueado"),
        "situacao":         col_index(headers_cli, "situacao"),
        "numero":           col_index(headers_cli, "numero"),
        "cep":              col_index(headers_cli, "cep"),
        "estado":           col_index(headers_cli, "estado"),
        "identificadorSexo": col_index(headers_cli, "identificadorSexo"),
    }

    codigos_clientes = set()

    for row_idx, row in enumerate(ws_clientes.iter_rows(min_row=2), start=2):
        values = [c.value for c in row]

        def val(col): return _to_str(values[idx_cli[col]]) if idx_cli.get(col) is not None else ""

        cod      = val("codigoCliente")
        tipo     = val("tipoPessoa")
        cpfcnpj  = val("cpfCnpj")
        nome     = val("nomeRazaoSocial")
        regime   = val("regime")
        bloq     = val("bloqueado").upper()
        sit      = val("situacao")
        numero   = val("numero")
        ie       = val("ie")
        sexo     = val("identificadorSexo")

        if cod == "":
            continue

        codigos_clientes.add(cod)
        summary["totalClientes"] += 1

        # codigoCliente — numérico
        if not _is_int_str(cod):
            _add_error(errors, "clientes", row_idx, "codigoCliente",
                       "codigoCliente deve ser numérico.", code="CODIGO_INVALIDO")

        # tipoPessoa — 1 ou 2
        if tipo not in ("1", "2"):
            _add_error(errors, "clientes", row_idx, "tipoPessoa",
                       "tipoPessoa deve ser '1' (Física) ou '2' (Jurídica).",
                       code="TIPO_PESSOA_INVALIDO")

        # cpfCnpj — obrigatório e válido
        if not cpfcnpj:
            _add_error(errors, "clientes", row_idx, "cpfCnpj",
                       "cpfCnpj é obrigatório.", code="CPFCNPJ_AUSENTE")
        else:
            d = re.sub(r'\D', '', cpfcnpj)
            if tipo == "1":
                if len(d) != 11:
                    _add_error(errors, "clientes", row_idx, "cpfCnpj",
                               f"CPF deve ter 11 dígitos (encontrado: {len(d)}).",
                               code="CPF_TAMANHO_INVALIDO")
                elif not _validar_cpf(d):
                    _add_error(errors, "clientes", row_idx, "cpfCnpj",
                               "CPF inválido (dígitos verificadores incorretos).",
                               code="CPF_INVALIDO")
            elif tipo == "2":
                if len(d) != 14:
                    _add_error(errors, "clientes", row_idx, "cpfCnpj",
                               f"CNPJ deve ter 14 dígitos (encontrado: {len(d)}).",
                               code="CNPJ_TAMANHO_INVALIDO")
                elif not _validar_cnpj(d):
                    _add_error(errors, "clientes", row_idx, "cpfCnpj",
                               "CNPJ inválido (dígitos verificadores incorretos).",
                               code="CNPJ_INVALIDO")

        # nomeRazaoSocial — obrigatório
        if not nome:
            _add_error(errors, "clientes", row_idx, "nomeRazaoSocial",
                       "nomeRazaoSocial é obrigatório.", code="NOME_AUSENTE")

        # regime — 1 a 4
        if regime not in ("1", "2", "3", "4"):
            _add_error(errors, "clientes", row_idx, "regime",
                       "regime deve ser 1 (Simples), 2 (Presumido), 3 (Real) ou 4 (MEI).",
                       code="REGIME_INVALIDO")

        # bloqueado — S ou N
        if bloq not in ("S", "N"):
            _add_error(errors, "clientes", row_idx, "bloqueado",
                       "bloqueado deve ser 'S' ou 'N'.", code="BLOQUEADO_INVALIDO")

        # situacao — 0 ou 1
        if sit not in ("0", "1"):
            _add_error(errors, "clientes", row_idx, "situacao",
                       "situacao deve ser '0' (inativo) ou '1' (ativo).",
                       code="SITUACAO_INVALIDA")

        # numero — obrigatório
        if not numero:
            _add_error(errors, "clientes", row_idx, "numero",
                       "numero e obrigatorio; informe o numero ou 'SN' para sem numero.",
                       code="NUMERO_AUSENTE")

        # ie — ISENTO ou apenas dígitos
        if ie and ie != "ISENTO" and not ie.isdigit():
            _add_error(errors, "clientes", row_idx, "ie",
                       f"ie deve ser 'ISENTO' ou apenas dígitos; recebido: '{ie}'.",
                       code="IE_INVALIDO")

        # identificadorSexo — 0, 1 ou 2
        if sexo and sexo not in ("0", "1", "2"):
            _add_error(errors, "clientes", row_idx, "identificadorSexo",
                       "identificadorSexo deve ser 0 (Não inf.), 1 (Masc.) ou 2 (Fem.).",
                       code="SEXO_INVALIDO")

    # ── Aba autorizados ───────────────────────────────────────────────────────
    if ws_autorizados:
        headers_aut = get_headers(ws_autorizados)
        idx_aut = {
            "codigoCliente": col_index(headers_aut, "codigoCliente"),
            "nome":          col_index(headers_aut, "nome"),
            "cpfCnpj":       col_index(headers_aut, "cpfCnpj"),
        }

        for row_idx, row in enumerate(ws_autorizados.iter_rows(min_row=2), start=2):
            values = [c.value for c in row]

            def val_aut(col): return _to_str(values[idx_aut[col]]) if idx_aut.get(col) is not None else ""

            cod_cli = val_aut("codigoCliente")
            nome    = val_aut("nome")
            cpf     = val_aut("cpfCnpj")

            if cod_cli == "" and nome == "":
                continue

            # codigoCliente deve existir na aba clientes
            if cod_cli not in codigos_clientes:
                _add_error(errors, "autorizados", row_idx, "codigoCliente",
                           f"codigoCliente '{cod_cli}' não existe na aba clientes.",
                           code="CODIGO_NAO_ENCONTRADO")

            # nome obrigatório
            if not nome:
                _add_error(errors, "autorizados", row_idx, "nome",
                           "nome do autorizado é obrigatório.", code="NOME_AUSENTE")

            # cpfCnpj obrigatório e válido
            if not cpf:
                _add_error(errors, "autorizados", row_idx, "cpfCnpj",
                           "cpfCnpj do autorizado é obrigatório.", code="CPFCNPJ_AUSENTE")
            else:
                d = re.sub(r'\D', '', cpf)
                if len(d) == 11:
                    if not _validar_cpf(d):
                        _add_error(errors, "autorizados", row_idx, "cpfCnpj",
                                   "CPF do autorizado inválido.", code="CPF_INVALIDO")
                elif len(d) == 14:
                    if not _validar_cnpj(d):
                        _add_error(errors, "autorizados", row_idx, "cpfCnpj",
                                   "CNPJ do autorizado inválido.", code="CNPJ_INVALIDO")
                else:
                    _add_error(errors, "autorizados", row_idx, "cpfCnpj",
                               f"cpfCnpj deve ter 11 (CPF) ou 14 (CNPJ) dígitos.",
                               code="CPFCNPJ_TAMANHO_INVALIDO")

    summary["totalErrors"] = len(errors)
    return {"ok": len(errors) == 0, "summary": summary, "errors": errors}


# ---------------------------------------------------------
# CLI: python output/xlsx_validator_clientes.py arquivo.xlsx
# ---------------------------------------------------------

if __name__ == "__main__":
    import sys
    import json

    if len(sys.argv) < 2:
        print("Uso: python output/xlsx_validator_clientes.py <arquivo.xlsx>")
        sys.exit(1)

    path = sys.argv[1]
    with open(path, "rb") as f:
        result = validate_workbook_clientes(f)

    print(json.dumps(result, ensure_ascii=False, indent=2))
    sys.exit(0 if result["ok"] else 1)
