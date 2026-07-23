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


def _is_decimal_str(v: str, allow_comma=True) -> bool:
    """
    Verifica se 'v' é um número decimal válido.
    Se allow_comma=True, aceita vírgula como separador decimal.
    """
    v = _to_str(v)
    if v == "":
        return False

    if allow_comma:
        # troca vírgula por ponto, remove pontos de milhar
        v2 = v.replace(".", "").replace(",", ".")
    else:
        v2 = v.replace(",", "").replace(".", "")

    try:
        float(v2)
        return True
    except ValueError:
        return False


def _add_error(errors, sheet, row, column, message, code=None):
    errors.append(
        {
            "sheet": sheet,
            "row": row,
            "column": column,
            "code": code or "VALIDATION_ERROR",
            "message": message,
        }
    )


def col_index(headers, col_name):
    try:
        return headers.index(col_name)
    except ValueError:
        return None


def col_any(headers, *names):
    """
    Retorna o índice da primeira coluna que existir entre os nomes passados.
    Ex.: col_any(headers, "cofinsCstSaida", "cofinsCSTSaida", "cofinsCst")
    """
    for name in names:
        idx = col_index(headers, name)
        if idx is not None:
            return idx
    return None


def sheet_any(wb, *names):
    """
    Retorna (sheet_name, worksheet) para o primeiro nome que existir no workbook.
    Útil para variações tipo "agrupamentoEan" / "agrupamentoEAN".
    """
    for name in names:
        if name in wb.sheetnames:
            return name, wb[name]
    return None, None


# -----------
BOOL_VALUES = {"true", "false", "s", "n"}
ALLOWED_DESC_CHARS = set("|?~=:!#.-()/+*_&%$@ ")


# ---------------------------------------------------------
# Função principal
# ---------------------------------------------------------


def validate_workbook(file_obj):
    """
    Recebe um arquivo .xlsx (objeto file-like ou path) e retorna
    um dicionário com ok/summary/errors.
    """
    if isinstance(file_obj, (str, bytes)):
        data = file_obj if isinstance(file_obj, bytes) else open(file_obj, "rb").read()
    else:
        data = file_obj.read()
    wb = load_workbook(filename=BytesIO(data), data_only=True)

    errors = []
    summary = {
        "sheets": {},
        "totalErrors": 0,
        "totalProdutosDados": 0,
    }

    # Abas esperadas (aceitando variações de nome)
    sheet_dados_name, ws_dados = sheet_any(wb, "dados", "Dados")
    sheet_agrup_name, ws_agrup = sheet_any(
        wb, "agrupamentoEan", "agrupamentoEAN", "agrupamento_ean"
    )
    sheet_precos_name, ws_precos = sheet_any(wb, "precos", "preços", "precosProdutos")
    sheet_classif_name, ws_classif = sheet_any(
        wb, "classificacaoMercadologica", "classificacao_mercadologica"
    )
    sheet_fiscal_name, ws_fiscal = sheet_any(
        wb, "dadosFiscaisEstaduais", "dados_fiscais_estaduais"
    )

    required_sheets = {
        "dados": ws_dados,
        "agrupamentoEan": ws_agrup,
        "precos": ws_precos,
        "classificacaoMercadologica": ws_classif,
        "dadosFiscaisEstaduais": ws_fiscal,
    }

    for logical_name, ws in required_sheets.items():
        if ws is None:
            _add_error(
                errors,
                logical_name,
                None,
                None,
                f"Aba obrigatória '{logical_name}' não encontrada no arquivo .xlsx.",
                code="SHEET_MISSING",
            )

    if ws_dados is None or ws_agrup is None or ws_precos is None or ws_classif is None or ws_fiscal is None:
        summary["totalErrors"] = len(errors)
        return {"ok": False, "summary": summary, "errors": errors}

    def get_headers(ws):
        first_row = next(ws.iter_rows(min_row=1, max_row=1))
        return [_to_str(c.value) for c in first_row]

    headers_dados = get_headers(ws_dados)
    headers_agrup = get_headers(ws_agrup)
    headers_precos = get_headers(ws_precos)
    headers_classif = get_headers(ws_classif)
    headers_fiscal = get_headers(ws_fiscal)

    # -----------------------------------------------------
    # ABA: dados
    # -----------------------------------------------------

    idx = {
        "codigoProduto": col_index(headers_dados, "codigoProduto"),
        "eanTributavel": col_index(headers_dados, "eanTributavel"),
        "codigoAlternativo": col_index(headers_dados, "codigoAlternativo"),
        "descricao": col_index(headers_dados, "descricao"),
        "descricaoResumida": col_index(headers_dados, "descricaoResumida"),
        "descricaoExpandida": col_index(headers_dados, "descricaoExpandida"),
        "bloqueadoVenda": col_index(headers_dados, "bloqueadoVenda"),
        "unidadeVenda": col_index(headers_dados, "unidadeVenda"),
        "marca": col_index(headers_dados, "marca"),
        "tipoPesoVariavel": col_index(headers_dados, "tipoPesoVariavel"),
        "vendaFracionada": col_index(headers_dados, "vendaFracionada"),
        "composto": col_index(headers_dados, "composto"),
        "quantidadeMaxima": col_index(headers_dados, "quantidadeMaxima"),
        "quantidadeMinima": col_index(headers_dados, "quantidadeMinima"),
        "idConcentrador": col_index(headers_dados, "idConcentrador"),
        "etiquetaGondola": col_index(headers_dados, "etiquetaGondola"),
        "etiquetaSeguranca": col_index(headers_dados, "etiquetaSeguranca"),
        "fatorConversao": col_index(headers_dados, "fatorConversao"),
        "fatorConversaoEntrada": col_index(headers_dados, "fatorConversaoEntrada"),
        "consultaRapida": col_index(headers_dados, "consultaRapida"),
        "unidadeMedidaTributavel": col_any(
            headers_dados,
            "unidadeMedidaTributavel",
            "unidadeTributavel",
            "unidadeMedida",
        ),
        "codigoAnp": col_index(headers_dados, "codigoAnp"),
        "pesoKg": col_index(headers_dados, "pesoKg"),
        "origemNacionalidade": col_index(headers_dados, "origemNacionalidade"),
        "cest": col_index(headers_dados, "cest"),
        "ncm": col_index(headers_dados, "ncm"),
        "incidePisCofins": col_index(headers_dados, "incidePisCofins"),
        "pisCstSaida": col_any(
            headers_dados,
            "pisCstSaida",
            "pisCSTSaida",
            "pisCST",
            "pisCst",
        ),
        "pisAliquota": col_index(headers_dados, "pisAliquota"),
        "cofinsCstSaida": col_any(
            headers_dados,
            "cofinsCstSaida",
            "cofinsCSTSaida",
            "cofinsCst",
            "cofinsCST",
        ),
        "cofinsAliquota": col_index(headers_dados, "cofinsAliquota"),
        "cofinsAliquotaReais": col_any(
            headers_dados,
            "cofinsAliquotaReais",
            "cofinsAliquotaEmReais",
        ),
    }

    required_dados_cols = [
        "codigoProduto",
        "eanTributavel",
        "descricao",
        "descricaoResumida",
        "descricaoExpandida",
        "bloqueadoVenda",
        "unidadeVenda",
        "tipoPesoVariavel",
        "vendaFracionada",
        "quantidadeMaxima",
        "quantidadeMinima",
        "fatorConversao",
        "fatorConversaoEntrada",
        "consultaRapida",
        "unidadeMedidaTributavel",
        "origemNacionalidade",
        "cest",
        "ncm",
        "pisCstSaida",
        "pisAliquota",
        "cofinsCstSaida",
        "cofinsAliquota",
    ]

    for col in required_dados_cols:
        if idx.get(col) is None:
            _add_error(
                errors,
                "dados",
                1,
                col,
                f"Coluna obrigatória '{col}' não encontrada na aba 'dados'.",
                code="COLUMN_MISSING",
            )

    codigo_produtos_dados = set()
    codigos_duplicados = set()

    for row_idx, row in enumerate(ws_dados.iter_rows(min_row=2), start=2):
        values = [c.value for c in row]

        cod = _to_str(values[idx["codigoProduto"]]) if idx["codigoProduto"] is not None else ""
        if cod == "":
            continue

        if not _is_int_str(cod):
            _add_error(errors, "dados", row_idx, "codigoProduto",
                "codigoProduto deve ser numérico inteiro, sem letras ou caracteres especiais.",
                code="CODIGO_INVALIDO")
        if len(cod) > 6:
            _add_error(errors, "dados", row_idx, "codigoProduto",
                "codigoProduto deve ter no máximo 6 dígitos.", code="CODIGO_TAMANHO")

        if cod in codigo_produtos_dados:
            codigos_duplicados.add(cod)
            _add_error(errors, "dados", row_idx, "codigoProduto",
                "codigoProduto repetido. Cada código deve aparecer apenas uma vez na aba 'dados'.",
                code="CODIGO_DUPLICADO")
        else:
            codigo_produtos_dados.add(cod)

        eanTrib = _to_str(values[idx["eanTributavel"]]) if idx["eanTributavel"] is not None else ""
        if eanTrib == "":
            _add_error(errors, "dados", row_idx, "eanTributavel",
                "eanTributavel é obrigatório.", code="EAN_TRIB_OBRIGATORIO")
        else:
            if not _is_int_str(eanTrib):
                _add_error(errors, "dados", row_idx, "eanTributavel",
                    "eanTributavel deve ser numérico inteiro, sem letras ou caracteres especiais.",
                    code="EAN_TRIB_INVALIDO")
            if len(eanTrib) > 14:
                _add_error(errors, "dados", row_idx, "eanTributavel",
                    "eanTributavel deve ter no máximo 14 dígitos.", code="EAN_TRIB_TAMANHO")

        if idx["codigoAlternativo"] is not None:
            codAlt = _to_str(values[idx["codigoAlternativo"]])
            if len(codAlt) > 14:
                _add_error(errors, "dados", row_idx, "codigoAlternativo",
                    "codigoAlternativo deve ter no máximo 14 caracteres.", code="CODALT_TAMANHO")
            if codAlt and not re.match(r"^[A-Za-z0-9]*$", codAlt):
                _add_error(errors, "dados", row_idx, "codigoAlternativo",
                    "codigoAlternativo deve conter apenas letras e números (sem caracteres especiais).",
                    code="CODALT_CARACTERES_INVALIDOS")

        desc = _to_str(values[idx["descricao"]]) if idx["descricao"] is not None else ""
        if desc == "":
            _add_error(errors, "dados", row_idx, "descricao",
                "descricao é obrigatória.", code="DESC_OBRIGATORIA")
        else:
            if desc != desc.upper():
                _add_error(errors, "dados", row_idx, "descricao",
                    "descricao deve estar em CAIXA ALTA.", code="DESC_CAIXA_ALTA")
            if len(desc) > 140:
                _add_error(errors, "dados", row_idx, "descricao",
                    "descricao deve ter no máximo 140 caracteres.", code="DESC_TAMANHO")
            for ch in desc:
                if ch.isalnum():
                    continue
                if ch not in ALLOWED_DESC_CHARS:
                    _add_error(errors, "dados", row_idx, "descricao",
                        f"descricao contém caractere inválido: '{ch}'.",
                        code="DESC_CARACTER_INVALIDO")
                    break

        descRes = _to_str(values[idx["descricaoResumida"]]) if idx["descricaoResumida"] is not None else ""
        if descRes == "":
            _add_error(errors, "dados", row_idx, "descricaoResumida",
                "descricaoResumida é obrigatória.", code="DESCRES_OBRIGATORIA")
        else:
            if descRes != descRes.upper():
                _add_error(errors, "dados", row_idx, "descricaoResumida",
                    "descricaoResumida deve estar em CAIXA ALTA.", code="DESCRES_CAIXA_ALTA")
            if len(descRes) > 40:
                _add_error(errors, "dados", row_idx, "descricaoResumida",
                    "descricaoResumida deve ter no máximo 40 caracteres.", code="DESCRES_TAMANHO")

        descExp = _to_str(values[idx["descricaoExpandida"]]) if idx["descricaoExpandida"] is not None else ""
        if descExp == "":
            _add_error(errors, "dados", row_idx, "descricaoExpandida",
                "descricaoExpandida é obrigatória.", code="DESCEXP_OBRIGATORIA")
        elif descExp != desc:
            _add_error(errors, "dados", row_idx, "descricaoExpandida",
                "descricaoExpandida deve repetir exatamente o conteúdo de descricao.",
                code="DESCEXP_DIVERGENTE")

        for bool_col in ["bloqueadoVenda", "tipoPesoVariavel", "vendaFracionada",
                          "composto", "etiquetaGondola", "etiquetaSeguranca",
                          "consultaRapida", "incidePisCofins"]:
            idx_col = idx.get(bool_col)
            if idx_col is None:
                continue
            val = _to_str(values[idx_col]).lower()
            if val and val not in BOOL_VALUES:
                _add_error(errors, "dados", row_idx, bool_col,
                    f"{bool_col} deve ser um dos valores: true, false, S, N.",
                    code="BOOLEANO_INVALIDO")

        uni = _to_str(values[idx["unidadeVenda"]]) if idx["unidadeVenda"] is not None else ""
        if uni == "":
            _add_error(errors, "dados", row_idx, "unidadeVenda",
                "unidadeVenda é obrigatória.", code="UNID_OBRIGATORIA")
        else:
            if len(uni) != 2 or not uni.isalpha() or uni != uni.upper():
                _add_error(errors, "dados", row_idx, "unidadeVenda",
                    "unidadeVenda deve ter exatamente 2 letras em CAIXA ALTA (ex.: UN, KG).",
                    code="UNID_INVALIDA")

        for qcol in ["quantidadeMaxima", "quantidadeMinima"]:
            idx_col = idx.get(qcol)
            val = _to_str(values[idx_col]) if idx_col is not None else ""
            if val == "":
                _add_error(errors, "dados", row_idx, qcol,
                    f"{qcol} é obrigatória.", code="QTD_OBRIGATORIA")
            elif not _is_int_str(val) or len(val) > 4:
                _add_error(errors, "dados", row_idx, qcol,
                    f"{qcol} deve ser numérico inteiro de até 4 dígitos.", code="QTD_INVALIDA")

        if idx["idConcentrador"] is not None:
            idc = _to_str(values[idx["idConcentrador"]])
            if idc and idc != cod:
                _add_error(errors, "dados", row_idx, "idConcentrador",
                    "idConcentrador deve, por padrão, ser igual ao codigoProduto.",
                    code="IDCONC_DIVERGENTE")

        if idx["etiquetaSeguranca"] is not None:
            etSeg = _to_str(values[idx["etiquetaSeguranca"]]).lower()
            if etSeg not in ("false", "n", ""):
                _add_error(errors, "dados", row_idx, "etiquetaSeguranca",
                    "etiquetaSeguranca está inativa e deve ser preenchida sempre como false.",
                    code="ETSEG_INVALIDA")

        for fcol in ["fatorConversao", "fatorConversaoEntrada"]:
            idx_col = idx.get(fcol)
            val = _to_str(values[idx_col]) if idx_col is not None else ""
            if val == "":
                _add_error(errors, "dados", row_idx, fcol,
                    f"{fcol} é obrigatório.", code="FATOR_OBRIGATORIO")
            elif not _is_int_str(val) or len(val) > 3:
                _add_error(errors, "dados", row_idx, fcol,
                    f"{fcol} deve ser numérico inteiro de até 3 dígitos.", code="FATOR_INVALIDO")

        umt_idx = idx.get("unidadeMedidaTributavel")
        if umt_idx is not None:
            umt = _to_str(values[umt_idx])
            if umt == "":
                _add_error(errors, "dados", row_idx, "unidadeMedidaTributavel",
                    "unidadeMedidaTributavel (unidadeTributavel na planilha) é obrigatória.",
                    code="UMT_OBRIGATORIA")
            elif not umt.isalpha() or len(umt) > 2 or umt != umt.upper():
                _add_error(errors, "dados", row_idx, "unidadeMedidaTributavel",
                    "unidadeMedidaTributavel deve conter apenas letras, em CAIXA ALTA e até 2 caracteres.",
                    code="UMT_INVALIDA")

        if idx["origemNacionalidade"] is not None:
            orig = _to_str(values[idx["origemNacionalidade"]])
            if orig == "":
                _add_error(errors, "dados", row_idx, "origemNacionalidade",
                    "origemNacionalidade é obrigatória (0 = Nacional, 1 = Internacional).",
                    code="ORIG_OBRIGATORIA")
            elif orig not in ("0", "1", "2", "3", "4", "5", "6", "7", "8"):
                _add_error(errors, "dados", row_idx, "origemNacionalidade",
                    "origemNacionalidade deve ser 0,1,2,3,4,5,6,7 ou 8",
                    code="ORIG_INVALIDA")

        if idx["cest"] is not None:
            cest_cell = row[idx["cest"]]
            cest_raw = cest_cell.value
            cest = _to_str(cest_raw)

            if cest == "":
                pass
            elif cest == "0":
                _add_error(errors, "dados", row_idx, "cest",
                    "cest não pode ser zero. Se não for aplicável, deixe a célula em branco.",
                    code="CEST_NAO_PODE_SER_ZERO")
            elif not _is_int_str(cest) or len(cest) != 7:
                _add_error(errors, "dados", row_idx, "cest",
                    "cest deve conter exatamente 7 dígitos numéricos, sem pontos, traços ou espaços.",
                    code="CEST_INVALIDO")
            elif cest_cell.data_type != "s":
                _add_error(errors, "dados", row_idx, "cest",
                    "cest deve estar formatado como TEXTO no Excel para preservar zeros à esquerda.",
                    code="CEST_DEVE_SER_TEXTO")

        if idx["ncm"] is not None:
            ncm = _to_str(values[idx["ncm"]])
            if ncm == "":
                _add_error(errors, "dados", row_idx, "ncm",
                    "ncm é obrigatório.", code="NCM_OBRIGATORIO")
            elif not _is_int_str(ncm) or len(ncm) != 8:
                _add_error(errors, "dados", row_idx, "ncm",
                    "ncm deve conter 8 dígitos numéricos, sem pontos, traços ou espaços.",
                    code="NCM_INVALIDO")

        pis_cst = _to_str(values[idx["pisCstSaida"]]) if idx["pisCstSaida"] is not None else ""
        pis_aliq = _to_str(values[idx["pisAliquota"]]) if idx["pisAliquota"] is not None else ""
        cof_cst = _to_str(values[idx["cofinsCstSaida"]]) if idx["cofinsCstSaida"] is not None else ""
        cof_aliq = _to_str(values[idx["cofinsAliquota"]]) if idx["cofinsAliquota"] is not None else ""

        if pis_cst == "":
            _add_error(errors, "dados", row_idx, "pisCstSaida",
                "pisCstSaida é obrigatório.", code="PIS_CST_OBRIGATORIO")
        elif not _is_int_str(pis_cst) or len(pis_cst) > 2:
            _add_error(errors, "dados", row_idx, "pisCstSaida",
                "pisCstSaida deve ser numérico contendo no máximo 2 dígitos.",
                code="PIS_CST_INVALIDO")

        if cof_cst == "":
            _add_error(errors, "dados", row_idx, "cofinsCstSaida",
                "cofinsCstSaida é obrigatório.", code="COFINS_CST_OBRIGATORIO")
        elif not _is_int_str(cof_cst) or len(cof_cst) > 2:
            _add_error(errors, "dados", row_idx, "cofinsCstSaida",
                "cofinsCstSaida deve ser numérico contendo no máximo 2 dígitos.",
                code="COFINS_CST_INVALIDO")

        if pis_cst == "1":
            if pis_aliq == "" or not _is_decimal_str(pis_aliq, allow_comma=True):
                _add_error(errors, "dados", row_idx, "pisAliquota",
                    "pisAliquota deve ser preenchida e numérica quando CST = 1.",
                    code="PIS_ALIQ_OBRIGATORIA")
        else:
            if pis_aliq not in ("", "0", "0,00", "0.00"):
                _add_error(errors, "dados", row_idx, "pisAliquota",
                    "pisAliquota deve ficar zerada quando CST diferente de 1.",
                    code="PIS_ALIQ_DEVERIA_SER_ZERO")

        if cof_cst == "1":
            if cof_aliq == "" or not _is_decimal_str(cof_aliq, allow_comma=True):
                _add_error(errors, "dados", row_idx, "cofinsAliquota",
                    "cofinsAliquota deve ser preenchida e numérica quando CST = 1.",
                    code="COFINS_ALIQ_OBRIGATORIA")
        else:
            if cof_aliq not in ("", "0", "0,00", "0.00"):
                _add_error(errors, "dados", row_idx, "cofinsAliquota",
                    "cofinsAliquota deve ficar zerada quando CST diferente de 1.",
                    code="COFINS_ALIQ_DEVERIA_SER_ZERO")

    summary["totalProdutosDados"] = len(codigo_produtos_dados)

    # -----------------------------------------------------
    # ABA: agrupamentoEan
    # -----------------------------------------------------

    idx_agrup = {
        "codigoProduto": col_index(headers_agrup, "codigoProduto"),
        "ean": col_any(headers_agrup, "ean", "EAN", "codigoBarra"),
        "principal": col_index(headers_agrup, "principal"),
        "fator": col_index(headers_agrup, "fator"),
        "precoVenda": col_any(headers_agrup, "precoVenda", "preco_venda"),
    }

    eans_vistos = set()
    principais_por_produto = {}

    for row_idx, row in enumerate(ws_agrup.iter_rows(min_row=2), start=2):
        values = [c.value for c in row]
        cod = _to_str(values[idx_agrup["codigoProduto"]]) if idx_agrup["codigoProduto"] is not None else ""
        ean = _to_str(values[idx_agrup["ean"]]) if idx_agrup["ean"] is not None else ""

        if cod == "" and ean == "":
            continue

        if cod == "":
            _add_error(errors, sheet_agrup_name or "agrupamentoEan", row_idx, "codigoProduto",
                "codigoProduto é obrigatório na aba agrupamentoEan.", code="COD_AGRUP_OBRIGATORIO")
        elif cod not in codigo_produtos_dados:
            _add_error(errors, sheet_agrup_name or "agrupamentoEan", row_idx, "codigoProduto",
                "codigoProduto da aba agrupamentoEan não existe na aba dados.",
                code="COD_AGRUP_INEXISTENTE")

        if ean == "":
            _add_error(errors, sheet_agrup_name or "agrupamentoEan", row_idx, "ean",
                "ean é obrigatório na aba agrupamentoEan.", code="EAN_OBRIGATORIO")
        else:
            if not _is_int_str(ean) or len(ean) > 14:
                _add_error(errors, sheet_agrup_name or "agrupamentoEan", row_idx, "ean",
                    "ean deve ser numérico inteiro, positivo, com até 14 dígitos.",
                    code="EAN_INVALIDO")
            if ean in eans_vistos:
                _add_error(errors, sheet_agrup_name or "agrupamentoEan", row_idx, "ean",
                    "ean não pode se repetir na planilha (coluna ean).", code="EAN_DUPLICADO")
            else:
                eans_vistos.add(ean)

        if idx_agrup["principal"] is not None:
            princ = _to_str(values[idx_agrup["principal"]]).lower()
            if princ and princ not in BOOL_VALUES:
                _add_error(errors, sheet_agrup_name or "agrupamentoEan", row_idx, "principal",
                    "principal deve ser true, false, S ou N.", code="PRINCIPAL_INVALIDO")
            if cod:
                if cod not in principais_por_produto:
                    principais_por_produto[cod] = []
                if princ in ("true", "s"):
                    principais_por_produto[cod].append(row_idx)

        if idx_agrup["fator"] is not None:
            fator = _to_str(values[idx_agrup["fator"]])
            if fator == "":
                fator = "1"
            if not _is_int_str(fator):
                _add_error(errors, sheet_agrup_name or "agrupamentoEan", row_idx, "fator",
                    "fator deve ser numérico inteiro, sem casas decimais.", code="FATOR_EAN_INVALIDO")

    for cod, linhas in principais_por_produto.items():
        if len(linhas) == 0:
            _add_error(errors, sheet_agrup_name or "agrupamentoEan", None, "principal",
                f"O produto {cod} deve ter pelo menos um EAN marcado como principal.",
                code="PRINCIPAL_AUSENTE")

    # -----------------------------------------------------
    # ABA: precos
    # -----------------------------------------------------

    idx_precos = {
        "numeroDaLoja": col_any(headers_precos, "numeroDaLoja", "loja", "numero_loja"),
        "codigoProduto": col_index(headers_precos, "codigoProduto"),
        "valorVendaVarejo": col_any(headers_precos, "valorVendaVarejo", "precoVendaVarejo"),
        "valorCusto": col_any(headers_precos, "valorCusto", "precoCusto"),
        "valorPmz": col_any(headers_precos, "valorPmz", "valorPMZ"),
        "estoque": col_index(headers_precos, "estoque"),
    }

    for row_idx, row in enumerate(ws_precos.iter_rows(min_row=2), start=2):
        values = [c.value for c in row]
        loja = _to_str(values[idx_precos["numeroDaLoja"]]) if idx_precos["numeroDaLoja"] is not None else ""
        cod = _to_str(values[idx_precos["codigoProduto"]]) if idx_precos["codigoProduto"] is not None else ""

        if loja == "" and cod == "":
            continue

        if loja == "" or not _is_int_str(loja) or len(loja) > 2:
            _add_error(errors, sheet_precos_name or "precos", row_idx, "numeroDaLoja",
                "numeroDaLoja deve ser numérico, positivo, com até 2 dígitos.", code="LOJA_INVALIDA")

        if cod == "":
            _add_error(errors, sheet_precos_name or "precos", row_idx, "codigoProduto",
                "codigoProduto é obrigatório na aba precos.", code="COD_PRECO_OBRIGATORIO")
        elif cod not in codigo_produtos_dados:
            _add_error(errors, sheet_precos_name or "precos", row_idx, "codigoProduto",
                "codigoProduto da aba precos não existe na aba dados.", code="COD_PRECO_INEXISTENTE")

        for money_col in ["valorVendaVarejo", "valorCusto", "valorPmz", "estoque"]:
            idx_col = idx_precos.get(money_col)
            val = _to_str(values[idx_col]) if idx_col is not None else ""
            if val != "" and not _is_decimal_str(val, allow_comma=True):
                _add_error(errors, sheet_precos_name or "precos", row_idx, money_col,
                    f"{money_col} deve estar no formato 0000,00 (usar vírgula, sem ponto como separador decimal).",
                    code="VALOR_INVALIDO")

    # -----------------------------------------------------
    # ABA: classificacaoMercadologica
    # -----------------------------------------------------

    idx_classif = {
        "codigoProduto": col_index(headers_classif, "codigoProduto"),
        "departamento": col_index(headers_classif, "departamento"),
        "categoria": col_index(headers_classif, "categoria"),
        "subcategoria": col_index(headers_classif, "subcategoria"),
        "segmento": col_index(headers_classif, "segmento"),
        "subsegmento": col_index(headers_classif, "subsegmento"),
    }

    sheet_name_classif = sheet_classif_name or "classificacaoMercadologica"

    for row_idx, row in enumerate(ws_classif.iter_rows(min_row=2), start=2):
        values = [c.value for c in row]

        cod_idx = idx_classif["codigoProduto"]
        cod = _to_str(values[cod_idx]) if cod_idx is not None else ""
        if cod == "":
            continue

        if cod not in codigo_produtos_dados:
            _add_error(errors, sheet_name_classif, row_idx, "codigoProduto",
                "codigoProduto da aba classificacaoMercadologica não existe na aba dados.",
                code="COD_CLASSIF_INEXISTENTE")

        for ccol in ["departamento", "categoria", "subcategoria", "segmento", "subsegmento"]:
            idx_col = idx_classif.get(ccol)
            if idx_col is None:
                _add_error(errors, sheet_name_classif, row_idx, ccol,
                    f"Coluna '{ccol}' não encontrada na aba classificacaoMercadologica.",
                    code="CLASSIF_COLUNA_INEXISTENTE")
                continue

            cell_val = values[idx_col]
            raw = "" if cell_val is None else str(cell_val)
            val = raw.strip()

            if val == "":
                _add_error(errors, sheet_name_classif, row_idx, ccol,
                    f"{ccol} é obrigatório (preencher com GERAL se não houver classificação).",
                    code="CLASSIF_OBRIGATORIA")
                continue

            if raw != val:
                _add_error(errors, sheet_name_classif, row_idx, ccol,
                    f"{ccol} não deve conter espaços antes ou depois. Ajuste para '{val}'.",
                    code="CLASSIF_ESPACOS_INDEVIDOS")

            if val != val.upper():
                _add_error(errors, sheet_name_classif, row_idx, ccol,
                    f"{ccol} deve estar em CAIXA ALTA.", code="CLASSIF_CAIXA_ALTA")

            if not re.match(r"^[A-Z]+(?:[ /][A-Z]+)*$", val):
                _add_error(errors, sheet_name_classif, row_idx, ccol,
                    f"{ccol} deve conter apenas letras e espaço simples entre palavras (ex.: 'OVOS DE GALINHA').",
                    code="CLASSIF_CARACTERES_INVALIDOS")

    # -----------------------------------------------------
    # ABA: dadosFiscaisEstaduais
    # -----------------------------------------------------

    idx_fiscal = {
        "loja": col_any(headers_fiscal, "loja", "numeroDaLoja"),
        "codigoProduto": col_index(headers_fiscal, "codigoProduto"),
        "estadoId": col_index(headers_fiscal, "estadoId"),
        "tributacao": col_index(headers_fiscal, "tributacao"),
        "aliquotaOriginal": col_index(headers_fiscal, "aliquotaOriginal"),
        "aliquotaEfetiva": col_index(headers_fiscal, "aliquotaEfetiva"),
        "reducao": col_index(headers_fiscal, "reducao"),
        "aliquotaIBPTFederal": col_index(headers_fiscal, "aliquotaIBPTFederal"),
        "aliquotaIBPTEstadual": col_index(headers_fiscal, "aliquotaIBPTEstadual"),
        "cstIcms": col_any(headers_fiscal, "cstIcms", "cstICMS"),
        "codigoBeneficioFiscal": col_index(headers_fiscal, "codigoBeneficioFiscal"),
        "aliquotaFCPICMS": col_index(headers_fiscal, "aliquotaFCPICMS"),
        "aliquotaADRem": col_index(headers_fiscal, "aliquotaADRem"),
        "codigoAnp": col_any(headers_fiscal, "codigoAnp", "anp"),
        "pesoKg": col_index(headers_fiscal, "pesoKg"),
        "codigoMotivoDesoneracao": col_index(headers_fiscal, "codigoMotivoDesoneracao"),
        "aliquotaDesoneracao": col_index(headers_fiscal, "aliquotaDesoneracao"),
    }

    for row_idx, row in enumerate(ws_fiscal.iter_rows(min_row=2), start=2):
        values = [c.value for c in row]
        loja = _to_str(values[idx_fiscal["loja"]]) if idx_fiscal["loja"] is not None else ""
        cod = _to_str(values[idx_fiscal["codigoProduto"]]) if idx_fiscal["codigoProduto"] is not None else ""

        if loja == "" and cod == "":
            continue

        if loja == "" or not _is_int_str(loja) or len(loja) > 2:
            _add_error(errors, sheet_fiscal_name or "dadosFiscaisEstaduais", row_idx, "loja",
                "loja deve ser numérico, positivo, com até 2 dígitos.", code="LOJA_FISCAL_INVALIDA")

        if cod == "":
            _add_error(errors, sheet_fiscal_name or "dadosFiscaisEstaduais", row_idx, "codigoProduto",
                "codigoProduto é obrigatório na aba dadosFiscaisEstaduais.", code="COD_FISCAL_OBRIGATORIO")
        elif cod not in codigo_produtos_dados:
            _add_error(errors, sheet_fiscal_name or "dadosFiscaisEstaduais", row_idx, "codigoProduto",
                "codigoProduto da aba dadosFiscaisEstaduais não existe na aba dados.",
                code="COD_FISCAL_INEXISTENTE")

        est = _to_str(values[idx_fiscal["estadoId"]]) if idx_fiscal["estadoId"] is not None else ""
        if est:
            if len(est) != 2 or not est.isalpha() or est != est.upper():
                _add_error(errors, sheet_fiscal_name or "dadosFiscaisEstaduais", row_idx, "estadoId",
                    "estadoId deve ser a sigla do estado, com 2 letras em CAIXA ALTA (ex.: MG, SP).",
                    code="UF_INVALIDA")

        cst = _to_str(values[idx_fiscal["cstIcms"]]) if idx_fiscal["cstIcms"] is not None else ""

        if cst == "":
            _add_error(errors, sheet_fiscal_name or "dadosFiscaisEstaduais", row_idx, "cstIcms",
                "cstIcms é obrigatório.", code="CSTICMS_OBRIGATORIO")
        elif not _is_int_str(cst) or len(cst) not in (1, 2, 3):
            _add_error(errors, sheet_fiscal_name or "dadosFiscaisEstaduais", row_idx, "cstIcms",
                "cstIcms deve ser numérico com 1, 2 ou 3 dígitos (ex.: 0, 20, 60, 102).",
                code="CSTICMS_INVALIDO")

        aliq_orig = _to_str(values[idx_fiscal["aliquotaOriginal"]]) if idx_fiscal["aliquotaOriginal"] is not None else ""
        aliq_efet = _to_str(values[idx_fiscal["aliquotaEfetiva"]]) if idx_fiscal["aliquotaEfetiva"] is not None else ""

        if cst in ("00", "20"):
            if aliq_orig == "" or not _is_decimal_str(aliq_orig, allow_comma=True):
                _add_error(errors, sheet_fiscal_name or "dadosFiscaisEstaduais", row_idx, "aliquotaOriginal",
                    "aliquotaOriginal deve ser preenchida e numérica quando cstIcms for 00 ou 20.",
                    code="ALIQ_ORIG_OBRIGATORIA")
            if aliq_efet == "" or not _is_decimal_str(aliq_efet, allow_comma=True):
                _add_error(errors, sheet_fiscal_name or "dadosFiscaisEstaduais", row_idx, "aliquotaEfetiva",
                    "aliquotaEfetiva deve ser preenchida e numérica quando cstIcms for 00 ou 20.",
                    code="ALIQ_EFET_OBRIGATORIA")

        if cst in ("60", "40", "41"):
            for cfield in ["aliquotaOriginal", "aliquotaEfetiva"]:
                idx_col = idx_fiscal.get(cfield)
                val = _to_str(values[idx_col]) if idx_col is not None else ""
                if val not in ("", "0", "0,00", "0.00"):
                    _add_error(errors, sheet_fiscal_name or "dadosFiscaisEstaduais", row_idx, cfield,
                        f"{cfield} deve estar zerada quando cstIcms for 60, 40 ou 41.",
                        code="ALIQ_DEVERIA_SER_ZERO")

        if idx_fiscal["aliquotaADRem"] is not None:
            raw_adrem = values[idx_fiscal["aliquotaADRem"]]
            adrem = _to_str(raw_adrem)

            if adrem == "":
                pass
            elif adrem == " ":
                _add_error(errors, sheet_fiscal_name or "dadosFiscaisEstaduais", row_idx, "aliquotaADRem",
                    "aliquotaADRem não pode ter espaço em branco, use zero ou informe a alíquota respectiva.",
                    code="ADREM_ZERO_NAO_PERMITIDO")
            elif not adrem.isdigit() or len(adrem) > 2:
                _add_error(errors, sheet_fiscal_name or "dadosFiscaisEstaduais", row_idx, "aliquotaADRem",
                    "aliquotaADRem deve ser numérico, positivo e conter no máximo 2 dígitos.",
                    code="ADREM_INVALIDO")

        if idx_fiscal["pesoKg"] is not None:
            p = _to_str(values[idx_fiscal["pesoKg"]])
            if p != "" and not _is_decimal_str(p, allow_comma=True):
                _add_error(errors, sheet_fiscal_name or "dadosFiscaisEstaduais", row_idx, "pesoKg",
                    "pesoKg deve ser numérico, podendo conter casas decimais (ex.: 10,5).",
                    code="PESOKG_INVALIDO")

        if idx_fiscal["aliquotaDesoneracao"] is not None:
            ad = _to_str(values[idx_fiscal["aliquotaDesoneracao"]])
            if ad != "" and not _is_decimal_str(ad, allow_comma=True):
                _add_error(errors, sheet_fiscal_name or "dadosFiscaisEstaduais", row_idx, "aliquotaDesoneracao",
                    "aliquotaDesoneracao deve estar no formato 00,00 (usar vírgula).",
                    code="DESONERACAO_INVALIDA")

    # -----------------------------------------------------
    # Finalização
    # -----------------------------------------------------

    summary["totalErrors"] = len(errors)
    ok = len(errors) == 0

    return {"ok": ok, "summary": summary, "errors": errors}


# ---------------------------------------------------------
# CLI: python output/xlsx_validator.py arquivo.xlsx
# ---------------------------------------------------------

if __name__ == "__main__":
    import sys
    import json

    if len(sys.argv) < 2:
        print("Uso: python output/xlsx_validator.py <arquivo.xlsx>")
        sys.exit(1)

    path = sys.argv[1]
    with open(path, "rb") as f:
        result = validate_workbook(f)

    print(json.dumps(result, ensure_ascii=False, indent=2))
    sys.exit(0 if result["ok"] else 1)
