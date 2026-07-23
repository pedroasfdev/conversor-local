# -*- coding: utf-8 -*-
"""
Smoke test do pipeline genérico contra um SQLite de demonstração.

Roda ponta a ponta sem interface e sem banco externo:
extração das 5 abas -> remap de pesáveis -> validação de conteúdo ->
geração do .xlsx -> validador oficial pós-geração.

Uso (da raiz do projeto):  python smoke_test.py
"""
import os
import sqlite3
import tempfile
import logging

logging.basicConfig(level=logging.INFO, format="%(message)s")

from core.config import RunConfig
from core import pipeline, schema


def build_demo_db() -> str:
    """Cria o SQLite de demonstração e devolve o caminho.

    Conteúdo: 1 produto normal | 1 pesável (KG) com EAN curto '123' |
    1 com estoque negativo | 1 cujo código (123) colide com o EAN do pesável.
    """
    db_path = os.path.join(tempfile.gettempdir(), "smoke_demo.sqlite")
    if os.path.exists(db_path):
        os.remove(db_path)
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
     ('1','7891000100103','ARROZ TIPO 1 5KG','UN','Local',5.0,'','19059090','01',1.65,'02',7.6),
     ('2','123','BANANA PRATA KG','KG','Local',0.0,'','08039000','01',1.65,'02',7.6),
     ('3','7890000000031','LEITE INTEGRAL 1L','UN','Local',1.0,'','04012010','01',1.65,'02',7.6),
     ('123','7899999999994','OLEO DE SOJA 900ML','UN','Local',0.9,'','15079011','01',1.65,'02',7.6);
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
    return db_path


def main() -> None:
    db_path = build_demo_db()

    # Modo genérico: o SAMPLE_SQL do schema serve direto; só derivamos
    # tipoPesoVariavel da unidade 'KG' para marcar o pesável.
    queries = dict(schema.SAMPLE_SQL)
    queries["dados"] = queries["dados"].replace(
        "    'false'             AS tipoPesoVariavel,",
        "    CASE WHEN p.unidade='KG' THEN 'true' ELSE 'false' END AS tipoPesoVariavel,")

    cfg = RunConfig(
        connection={"dbtype": "sqlite", "database": db_path},
        erp="generic", queries=queries, remap_pesaveis=True,
        output_dir=tempfile.gettempdir(), strict=False,
    )

    s = pipeline.run_produtos(cfg)

    assert s.ok is True, s.errors
    assert s.alterados == 2, f"esperado 2 alterados, veio {s.alterados}"
    assert s.post_validation.get("ok") is True, s.post_validation
    assert s.post_validation["summary"]["totalErrors"] == 0, s.post_validation

    print("\nSMOKE TEST OK")
    print("  counts:", s.counts)
    print("  alterados:", s.alterados, "(2->123, 123->124)")
    print("  totalErrors:", s.post_validation["summary"]["totalErrors"])
    print("  arquivo:", s.output_path)


if __name__ == "__main__":
    main()
