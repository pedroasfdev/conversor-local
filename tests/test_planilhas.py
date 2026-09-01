# -*- coding: utf-8 -*-
"""Módulo /planilhas: leitura/detecção e substituição em massa por ID."""
import io

import pandas as pd
import pytest

from core.errors import ConversionError
from planilhas import loader, operations
from planilhas.operations.base import OperationContext
from planilhas.store import Dataset


def _ds(role: str, df: pd.DataFrame, filename: str = "x.xlsx") -> Dataset:
    return Dataset(id=role, filename=filename, kind="excel", raw=b"", df=df)


def _ctx(alvo: pd.DataFrame, ref: pd.DataFrame, **params) -> OperationContext:
    return OperationContext(
        datasets={"alvo": _ds("alvo", alvo, "a.xlsx"),
                  "referencia": _ds("referencia", ref, "b.xlsx")},
        params=params, log=lambda m: None)


OP = operations.get("substituir_por_id")


# --------------------------------------------------------------------------- #
# loader
# --------------------------------------------------------------------------- #
def test_detecta_separador_ponto_e_virgula():
    assert loader.detect_sep("a;b;c\n1;2;3\n4;5;6") == ";"


def test_detecta_separador_virgula():
    assert loader.detect_sep("a,b,c\n1,2,3") == ","


def test_detecta_encoding_latin1_quando_nao_e_utf8():
    assert loader.detect_encoding("Ração".encode("latin1")) in ("cp1252",
                                                                "latin1")


def test_csv_preserva_codigo_com_zero_a_esquerda():
    # ID de ERP com zero à esquerda não pode virar número
    raw = "codigo;preco\n0012345;10,50\n0067890;3,00\n".encode("utf-8")
    df = loader.load(raw, "t.csv")["df"]
    assert list(df["codigo"]) == ["0012345", "0067890"]
    assert df["preco"].tolist() == [10.5, 3.0]


def test_csv_preserva_ean_de_13_digitos_como_texto():
    raw = "ean\n7891234567895\n7899999999994\n".encode("utf-8")
    df = loader.load(raw, "t.csv")["df"]
    # 13 dígitos ainda cabem em float, mas 16+ não; o guard principal aqui é
    # não quebrar o valor — comparar como texto deve funcionar
    assert loader.cell_str(df["ean"].iloc[0]) == "7891234567895"


def test_csv_numero_com_milhar_pt_br():
    raw = "valor\n1.234\n2.500\n".encode("utf-8")
    df = loader.load(raw, "t.csv")["df"]
    assert df["valor"].tolist() == [1234, 2500]


def _xlsx(df: pd.DataFrame, sheet: str = "Sheet1") -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        df.to_excel(xw, sheet_name=sheet, index=False)
    return buf.getvalue()


def test_xlsx_preserva_texto_com_zero_a_esquerda():
    # regressão: read_excel com inferência padrão vira 99991 e some com o
    # zero à esquerda, mesmo a célula sendo texto no arquivo
    raw = _xlsx(pd.DataFrame({"codigo": ["0099991", "0000123"]}))
    df = loader.load(raw, "t.xlsx")["df"]
    assert df["codigo"].tolist() == ["0099991", "0000123"]


def test_xlsx_mantem_numero_como_numero():
    raw = _xlsx(pd.DataFrame({"preco": [10.5, 3.0], "qtd": [1, 2]}))
    df = loader.load(raw, "t.xlsx")["df"]
    assert pd.api.types.is_numeric_dtype(df["preco"])
    assert pd.api.types.is_numeric_dtype(df["qtd"])


def test_xlsx_mantem_data_como_data():
    raw = _xlsx(pd.DataFrame({"dt": pd.to_datetime(["2026-01-31",
                                                    "2026-02-01"])}))
    df = loader.load(raw, "t.xlsx")["df"]
    assert loader.infer_type(df["dt"]) == "data"


def test_xlsx_lista_abas_e_troca_de_aba():
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        pd.DataFrame({"a": [1]}).to_excel(xw, sheet_name="Primeira",
                                          index=False)
        pd.DataFrame({"b": [2]}).to_excel(xw, sheet_name="Segunda",
                                          index=False)
    raw = buf.getvalue()
    info = loader.load(raw, "t.xlsx")
    assert info["sheets"] == ["Primeira", "Segunda"]
    assert info["sheet"] == "Primeira"
    assert list(loader.load(raw, "t.xlsx", sheet="Segunda")["df"].columns) \
        == ["b"]


def test_extensao_nao_suportada():
    with pytest.raises(ConversionError):
        loader.load(b"x", "arquivo.pdf")


def test_profile_conta_vazios_e_tipos():
    df = pd.DataFrame({"nome": ["a", "", None], "qtd": [1, 2, None]})
    perfil = {c["name"]: c for c in loader.build_profile(df)}
    assert perfil["nome"]["nulls"] == 2
    assert perfil["nome"]["type"] == "texto"
    assert perfil["qtd"]["type"] == "número"
    assert perfil["qtd"]["nulls"] == 1


def test_rows_page_pagina_e_vira_texto():
    df = pd.DataFrame({"a": range(100)})
    pagina = loader.rows_page(df, 10, 5)
    assert len(pagina) == 5
    assert pagina[0] == {"a": "10"}


def test_cell_str_nao_deixa_ponto_zero_em_inteiro():
    assert loader.cell_str(123.0) == "123"
    assert loader.cell_str(float("nan")) == ""


# --------------------------------------------------------------------------- #
# substituição por ID
# --------------------------------------------------------------------------- #
def test_substitui_valor_quando_id_bate():
    alvo = pd.DataFrame({"id": ["1", "2"], "preco": [10.0, 20.0]})
    ref = pd.DataFrame({"cod": ["1", "2"], "novo": [11.0, 22.0]})
    res = OP.run(_ctx(alvo, ref, id_alvo="id", id_ref="cod",
                      regras=[{"target": "preco", "source": "novo"}]))
    stats = {s["label"]: s["value"] for s in res.stats}
    assert stats["casaram"] == 2
    assert stats["células alteradas"] == 2


def test_id_sem_correspondencia_mantem_valor_original():
    alvo = pd.DataFrame({"id": ["1", "999"], "preco": [10.0, 20.0]})
    ref = pd.DataFrame({"cod": ["1"], "novo": [11.0]})
    ctx = _ctx(alvo, ref, id_alvo="id", id_ref="cod",
               regras=[{"target": "preco", "source": "novo"}])
    res = OP.run(ctx)
    stats = {s["label"]: s["value"] for s in res.stats}
    assert stats["não casaram"] == 1
    # a linha órfã continua com o valor que tinha — nunca é esvaziada
    csv = [f for f in res.files if f.key == "nao_encontrados"][0]
    texto = csv.data.decode("utf-8-sig")
    assert "999" in texto
    xlsx = [f for f in res.files if f.key == "planilha"][0]
    saida = pd.read_excel(io.BytesIO(xlsx.data))
    assert saida.loc[saida["id"] == 999, "preco"].iloc[0] == 20.0


def test_valor_nulo_na_referencia_nao_apaga_por_engano():
    # ID casa, mas a coluna de origem está vazia em B: o vazio é o valor novo
    alvo = pd.DataFrame({"id": ["1"], "obs": ["antigo"]})
    ref = pd.DataFrame({"cod": ["1"], "obs_nova": [None]})
    res = OP.run(_ctx(alvo, ref, id_alvo="id", id_ref="cod",
                      regras=[{"target": "obs", "source": "obs_nova"}]))
    stats = {s["label"]: s["value"] for s in res.stats}
    assert stats["casaram"] == 1
    assert stats["células alteradas"] == 1


def test_normalizacao_de_id_trim_e_caixa():
    alvo = pd.DataFrame({"id": [" abc "], "v": ["x"]})
    ref = pd.DataFrame({"cod": ["ABC"], "v2": ["y"]})
    res = OP.run(_ctx(alvo, ref, id_alvo="id", id_ref="cod", trim=True,
                      case_insensitive=True,
                      regras=[{"target": "v", "source": "v2"}]))
    assert {s["label"]: s["value"] for s in res.stats}["casaram"] == 1


def test_sem_normalizacao_o_id_nao_bate():
    alvo = pd.DataFrame({"id": [" abc "], "v": ["x"]})
    ref = pd.DataFrame({"cod": ["ABC"], "v2": ["y"]})
    res = OP.run(_ctx(alvo, ref, id_alvo="id", id_ref="cod", trim=False,
                      case_insensitive=False,
                      regras=[{"target": "v", "source": "v2"}]))
    assert {s["label"]: s["value"] for s in res.stats}["casaram"] == 0


def test_id_numerico_casa_com_id_texto():
    # A traz o ID como número (Excel) e B como texto (CSV) — caso clássico
    alvo = pd.DataFrame({"id": [1.0, 2.0], "v": ["a", "b"]})
    ref = pd.DataFrame({"cod": ["1", "2"], "v2": ["x", "y"]})
    res = OP.run(_ctx(alvo, ref, id_alvo="id", id_ref="cod",
                      regras=[{"target": "v", "source": "v2"}]))
    assert {s["label"]: s["value"] for s in res.stats}["casaram"] == 2


def test_duplicado_na_referencia_avisa_e_usa_o_primeiro():
    alvo = pd.DataFrame({"id": ["1"], "v": ["a"]})
    ref = pd.DataFrame({"cod": ["1", "1"], "v2": ["primeiro", "segundo"]})
    res = OP.run(_ctx(alvo, ref, id_alvo="id", id_ref="cod",
                      regras=[{"target": "v", "source": "v2"}]))
    assert any("duplicado" in w for w in res.warnings)
    assert res.changes[0]["para"] == "primeiro"


def test_id_vazio_nao_casa_com_outro_vazio():
    alvo = pd.DataFrame({"id": ["", "1"], "v": ["a", "b"]})
    ref = pd.DataFrame({"cod": ["", "1"], "v2": ["x", "y"]})
    res = OP.run(_ctx(alvo, ref, id_alvo="id", id_ref="cod",
                      regras=[{"target": "v", "source": "v2"}]))
    stats = {s["label"]: s["value"] for s in res.stats}
    assert stats["casaram"] == 1
    assert any("ID vazio" in w for w in res.warnings)


def test_valor_igual_nao_conta_como_alteracao():
    alvo = pd.DataFrame({"id": ["1"], "v": ["mesmo"]})
    ref = pd.DataFrame({"cod": ["1"], "v2": ["mesmo"]})
    res = OP.run(_ctx(alvo, ref, id_alvo="id", id_ref="cod",
                      regras=[{"target": "v", "source": "v2"}]))
    stats = {s["label"]: s["value"] for s in res.stats}
    assert stats["casaram"] == 1
    assert stats["células alteradas"] == 0


def test_colunas_e_ordem_preservadas_na_saida():
    alvo = pd.DataFrame({"id": ["1"], "a": [1], "b": ["x"], "c": [2.5]})
    ref = pd.DataFrame({"cod": ["1"], "b2": ["y"]})
    res = OP.run(_ctx(alvo, ref, id_alvo="id", id_ref="cod",
                      regras=[{"target": "b", "source": "b2"}]))
    xlsx = [f for f in res.files if f.key == "planilha"][0]
    saida = pd.read_excel(io.BytesIO(xlsx.data))
    assert list(saida.columns) == ["id", "a", "b", "c"]
    assert saida["b"].iloc[0] == "y"


def test_relatorio_de_nao_encontrados_so_sai_quando_ha_orfaos():
    alvo = pd.DataFrame({"id": ["1"], "v": ["a"]})
    ref = pd.DataFrame({"cod": ["1"], "v2": ["b"]})
    res = OP.run(_ctx(alvo, ref, id_alvo="id", id_ref="cod",
                      regras=[{"target": "v", "source": "v2"}]))
    assert [f.key for f in res.files] == ["planilha"]


# --------------------------------------------------------------------------- #
# saída: o arquivo baixado é o original, com todas as abas
# --------------------------------------------------------------------------- #
def _ds_excel(raw: bytes, sheet: str, filename: str = "a.xlsx") -> Dataset:
    """Dataset como o upload produz: bytes originais + df da aba escolhida."""
    info = loader.load(raw, filename, sheet=sheet)
    return Dataset(id="alvo", filename=filename, kind=info["kind"], raw=raw,
                   df=info["df"], sheets=info["sheets"], sheet=info["sheet"])


def _run_com_alvo(ds_alvo: Dataset, ref: pd.DataFrame, **params):
    ctx = OperationContext(
        datasets={"alvo": ds_alvo,
                  "referencia": _ds("referencia", ref, "b.xlsx")},
        params=params, log=lambda m: None)
    return OP.run(ctx)


def test_saida_preserva_as_demais_abas_do_arquivo():
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        pd.DataFrame({"id": ["1", "2"], "v": ["a", "b"]}).to_excel(
            xw, sheet_name="Produtos", index=False)
        pd.DataFrame({"outra": ["intocada"]}).to_excel(
            xw, sheet_name="Fornecedores", index=False)
        pd.DataFrame({"x": [1]}).to_excel(xw, sheet_name="Notas", index=False)

    res = _run_com_alvo(
        _ds_excel(buf.getvalue(), "Produtos"),
        pd.DataFrame({"cod": ["1"], "v2": ["NOVO"]}),
        id_alvo="id", id_ref="cod",
        regras=[{"target": "v", "source": "v2"}])

    saida = io.BytesIO([f for f in res.files if f.key == "planilha"][0].data)
    abas = pd.read_excel(saida, sheet_name=None)
    assert list(abas.keys()) == ["Produtos", "Fornecedores", "Notas"]
    assert abas["Produtos"]["v"].tolist() == ["NOVO", "b"]
    assert abas["Fornecedores"]["outra"].tolist() == ["intocada"]


def test_saida_preserva_formatacao_e_formulas_das_outras_colunas():
    from openpyxl import Workbook, load_workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.title = "Dados"
    ws.append(["id", "v", "calc"])
    ws.append(["1", "a", "=LEN(B2)"])
    ws.append(["2", "b", "=LEN(B3)"])
    ws["A1"].font = Font(bold=True)
    ws.column_dimensions["B"].width = 42
    buf = io.BytesIO()
    wb.save(buf)

    res = _run_com_alvo(
        _ds_excel(buf.getvalue(), "Dados"),
        pd.DataFrame({"cod": ["1"], "v2": ["NOVO"]}),
        id_alvo="id", id_ref="cod",
        regras=[{"target": "v", "source": "v2"}])

    out = load_workbook(
        io.BytesIO([f for f in res.files if f.key == "planilha"][0].data))
    ws2 = out["Dados"]
    assert ws2["B2"].value == "NOVO"
    assert ws2["C2"].value == "=LEN(B2)"        # fórmula intacta
    assert ws2["A1"].font.bold is True          # formatação intacta
    assert ws2.column_dimensions["B"].width == 42


def test_saida_nao_mexe_em_celula_que_nao_mudou():
    from openpyxl import Workbook, load_workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.title = "Dados"
    ws.append(["id", "v"])
    ws.append(["1", "igual"])
    ws.append(["2", "muda"])
    ws["B2"].font = Font(italic=True)
    buf = io.BytesIO()
    wb.save(buf)

    res = _run_com_alvo(
        _ds_excel(buf.getvalue(), "Dados"),
        pd.DataFrame({"cod": ["1", "2"], "v2": ["igual", "NOVO"]}),
        id_alvo="id", id_ref="cod",
        regras=[{"target": "v", "source": "v2"}])

    ws2 = load_workbook(io.BytesIO(
        [f for f in res.files if f.key == "planilha"][0].data))["Dados"]
    assert ws2["B2"].value == "igual" and ws2["B2"].font.italic is True
    assert ws2["B3"].value == "NOVO"


def test_saida_com_tabela_deslocada_escreve_na_celula_fisica_certa():
    # Aba com linha de título antes da tabela: o pandas usa a linha 1 como
    # cabeçalho e as colunas viram "Unnamed: N". O writeback tem que gravar
    # na célula física correta mesmo assim.
    from openpyxl import Workbook, load_workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.title = "Rel"
    ws["B2"] = "RELATÓRIO DE PRODUTOS"
    ws["C4"], ws["D4"] = "id", "v"
    ws["C5"], ws["D5"] = "1", "a"
    ws["C6"], ws["D6"] = "2", "b"
    buf = io.BytesIO()
    wb.save(buf)

    ds = _ds_excel(buf.getvalue(), "Rel")
    assert list(ds.df.columns) == ["Unnamed: 0", "Unnamed: 1", "Unnamed: 2",
                                   "Unnamed: 3"]
    res = _run_com_alvo(ds, pd.DataFrame({"cod": ["2"], "v2": ["NOVO"]}),
                        id_alvo="Unnamed: 2", id_ref="cod",
                        regras=[{"target": "Unnamed: 3", "source": "v2"}])

    ws2 = load_workbook(io.BytesIO(
        [f for f in res.files if f.key == "planilha"][0].data))["Rel"]
    assert ws2["D6"].value == "NOVO"          # a linha do id '2'
    assert ws2["D5"].value == "a"             # a de cima, intocada
    assert ws2["D4"].value == "v"             # o cabeçalho real, intocado
    assert ws2["B2"].value == "RELATÓRIO DE PRODUTOS"


def test_saida_de_csv_continua_sendo_xlsx_de_aba_unica():
    raw = "id;v\n1;a\n".encode("utf-8")
    info = loader.load(raw, "t.csv")
    ds = Dataset(id="alvo", filename="t.csv", kind="csv", raw=raw,
                 df=info["df"], sep=info["sep"], encoding=info["encoding"])
    res = _run_com_alvo(ds, pd.DataFrame({"cod": ["1"], "v2": ["NOVO"]}),
                        id_alvo="id", id_ref="cod",
                        regras=[{"target": "v", "source": "v2"}])
    arq = [f for f in res.files if f.key == "planilha"][0]
    assert arq.filename.endswith(".xlsx")
    assert pd.read_excel(io.BytesIO(arq.data))["v"].tolist() == ["NOVO"]


def test_writeback_cai_no_plano_b_quando_o_cabecalho_some():
    from planilhas import writeback
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        pd.DataFrame({"id": ["1"], "v": ["a"]}).to_excel(
            xw, sheet_name="Dados", index=False)
        pd.DataFrame({"z": [9]}).to_excel(xw, sheet_name="Outra", index=False)
    ds = _ds_excel(buf.getvalue(), "Dados")
    # colunas que não existem na aba: o cabeçalho não é localizável
    df_torto = ds.df.rename(columns={"v": "inexistente"})
    data, ext, _ = writeback.build(ds, df_torto, {})
    abas = pd.read_excel(io.BytesIO(data), sheet_name=None)
    assert ext == "xlsx"
    assert list(abas.keys()) == ["Dados", "Outra"]   # nenhuma aba se perde


# --------------------------------------------------------------------------- #
# validação de configuração
# --------------------------------------------------------------------------- #
def test_validate_exige_regra():
    ctx = _ctx(pd.DataFrame({"id": ["1"]}), pd.DataFrame({"cod": ["1"]}),
               id_alvo="id", id_ref="cod", regras=[])
    assert any("regra" in e for e in OP.validate(ctx))


def test_validate_rejeita_coluna_inexistente():
    ctx = _ctx(pd.DataFrame({"id": ["1"], "v": ["a"]}),
               pd.DataFrame({"cod": ["1"]}), id_alvo="id", id_ref="cod",
               regras=[{"target": "v", "source": "nao_existe"}])
    assert any("origem inexistente" in e for e in OP.validate(ctx))


def test_validate_rejeita_dois_destinos_iguais():
    ctx = _ctx(pd.DataFrame({"id": ["1"], "v": ["a"]}),
               pd.DataFrame({"cod": ["1"], "x": ["b"], "y": ["c"]}),
               id_alvo="id", id_ref="cod",
               regras=[{"target": "v", "source": "x"},
                       {"target": "v", "source": "y"}])
    assert any("já é destino" in e for e in OP.validate(ctx))


def test_validate_exige_planilha_de_referencia():
    ctx = OperationContext(datasets={"alvo": _ds("alvo", pd.DataFrame())},
                           params={})
    assert any("referência" in e.lower() for e in OP.validate(ctx))


# --------------------------------------------------------------------------- #
# registro plugável
# --------------------------------------------------------------------------- #
def test_operacao_registrada_expoe_spec_para_o_frontend():
    spec = [s for s in operations.all_specs()
            if s["name"] == "substituir_por_id"][0]
    assert [i["role"] for i in spec["inputs"]] == ["alvo", "referencia"]
    assert {f["type"] for f in spec["fields"]} <= set(
        ("column", "bool", "text", "select", "rules"))
