# -*- coding: utf-8 -*-
"""Pipeline genérico ponta a ponta contra um SQLite temporário."""
import sqlite3

import openpyxl
import pytest

from core import schema
from core.config import RunConfig
from core import pipeline


@pytest.fixture
def demo_db(tmp_path):
    """Banco de demonstração: 1 normal | 1 pesável (KG) com EAN curto '123' |
    1 com estoque negativo | 1 cujo código (123) colide com o EAN do pesável."""
    db_path = tmp_path / "demo.sqlite"
    con = sqlite3.connect(db_path)
    con.executescript("""
    CREATE TABLE produtos (codigo TEXT, ean TEXT, descricao TEXT, unidade TEXT,
        marca TEXT, peso REAL, cest TEXT, ncm TEXT, pis_cst TEXT, pis_aliq REAL,
        cofins_cst TEXT, cofins_aliq REAL);
    CREATE TABLE produto_eans (codigo_produto TEXT, ean TEXT, principal TEXT);
    CREATE TABLE precos (codigo TEXT, venda REAL, custo REAL, pmz REAL, estoque REAL);
    CREATE TABLE classificacao (codigo TEXT, depto TEXT, categoria TEXT, subcategoria TEXT);
    CREATE TABLE fiscal_estadual (codigo TEXT, uf TEXT, aliq REAL, cst TEXT, peso REAL);
    INSERT INTO produtos VALUES
     ('1','7891000100103','ARROZ TIPO 1 5KG','UN','Local',5.0,'','19059090','01',1.65,'01',1.65),
     ('2','123','BANANA PRATA KG','KG','Local',0.0,'','08039000','01',1.65,'01',1.65),
     ('3','7890000000031','LEITE INTEGRAL 1L','UN','Local',1.0,'','04012010','01',1.65,'01',1.65),
     ('123','7899999999994','OLEO DE SOJA 900ML','UN','Local',0.9,'','15079011','01',1.65,'01',1.65);
    INSERT INTO produto_eans VALUES
     ('1','7891000100103','true'),('2','123','true'),
     ('3','7890000000031','true'),('123','7899999999994','true');
    INSERT INTO precos VALUES
     ('1',25.90,20.0,21.0,10.0),('2',5.99,3.0,3.5,50.0),
     ('3',4.50,3.2,3.4,-8.0),('123',7.80,6.0,6.2,30.0);
    INSERT INTO classificacao VALUES
     ('1','MERCEARIA','GRAOS','ARROZ'),('2','HORTIFRUTI','FRUTAS','BANANA'),
     ('3','LATICINIOS','LEITES','INTEGRAL'),('123','MERCEARIA','OLEOS','SOJA');
    INSERT INTO fiscal_estadual VALUES
     ('1','MG',18.0,'00',5.0),('2','MG',18.0,'00',0.0),
     ('3','MG',18.0,'00',1.0),('123','MG',18.0,'00',0.9);
    """)
    con.commit()
    con.close()
    return str(db_path)


def _config(demo_db, tmp_path):
    queries = dict(schema.SAMPLE_SQL)
    queries["dados"] = queries["dados"].replace(
        "    'false'             AS tipoPesoVariavel,",
        "    CASE WHEN p.unidade='KG' THEN 'true' ELSE 'false' END AS tipoPesoVariavel,")
    return RunConfig(
        connection={"dbtype": "sqlite", "database": demo_db},
        erp="generic", queries=queries, remap_pesaveis=True,
        output_dir=str(tmp_path / "saida"), strict=False,
    )


def test_pipeline_produtos_ponta_a_ponta(demo_db, tmp_path):
    s = pipeline.run_produtos(_config(demo_db, tmp_path))

    # resumo
    assert s.ok is True
    assert s.counts == {"dados": 4, "agrupamentoEan": 4, "precos": 4,
                        "classificacaoMercadologica": 4,
                        "dadosFiscaisEstaduais": 4}
    assert s.alterados == 2

    # validador oficial pós-geração
    assert s.post_validation["ok"] is True
    assert s.post_validation["summary"]["totalErrors"] == 0

    # arquivo e abas
    wb = openpyxl.load_workbook(s.output_path)
    assert wb.sheetnames == [
        "dados", "agrupamentoEan", "precos", "classificacaoMercadologica",
        "dadosFiscaisEstaduais", "codigosAlterados"]

    # codigosAlterados: pesável 2->123, produto colidido 123->124
    ws = wb["codigosAlterados"]
    pares = {(r[0], r[1]) for r in ws.iter_rows(min_row=2, values_only=True)}
    assert pares == {(2, 123), (123, 124)}

    # estoque negativo (produto original 3) sai zerado como '0,00'
    ws = wb["precos"]
    hdr = [c.value for c in ws[1]]
    i_cod, i_est = hdr.index("codigoProduto"), hdr.index("estoque")
    estoques = {r[i_cod]: r[i_est]
                for r in ws.iter_rows(min_row=2, values_only=True)}
    assert estoques[3] == "0,00"


def test_pipeline_sem_remap_nao_altera_codigos(demo_db, tmp_path):
    cfg = _config(demo_db, tmp_path)
    cfg.remap_pesaveis = False
    s = pipeline.run_produtos(cfg)
    assert s.alterados == 0
    wb = openpyxl.load_workbook(s.output_path)
    assert "codigosAlterados" not in wb.sheetnames
