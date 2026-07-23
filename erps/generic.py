# -*- coding: utf-8 -*-
"""
Extractor GENÉRICO: o usuário escreve um SELECT ... AS <colunaDestino> por aba.

É o caminho padrão para um ERP ainda não mapeado — entra no MESMO pipeline
de transformação/validação dos extractors dedicados. Quando as regras do ERP
estabilizam, promove-se a um extractor dedicado em erps/.
"""
import pandas as pd

from core import schema
from core.errors import ExtractionError
from erps.base import ClientesData, Extractor, RawData
from erps.registry import register

# aba do layout -> campo do RawData
_SHEET_TO_FIELD = {
    "dados": "produtos",
    "agrupamentoEan": "eans",
    "precos": "precos",
    "classificacaoMercadologica": "classificacao",
    "dadosFiscaisEstaduais": "fiscais",
}


@register
class GenericExtractor(Extractor):
    name = "generic"
    label = "Genérico (SQL por aba)"
    dbtypes = ("postgresql", "mysql", "sqlserver", "firebird", "sqlite")
    capabilities = frozenset({"produtos", "clientes"})

    def _run_sheet(self, sheet: str, sql: str) -> pd.DataFrame:
        df = schema.canonicalize_columns(self.q(sql))
        required = set(schema.REQUIRED.get(sheet, []))
        missing = sorted(required - set(df.columns))
        if missing:
            raise ExtractionError(
                f"Aba '{sheet}': a consulta não retornou coluna(s) "
                f"obrigatória(s): {', '.join(missing)}")
        self.log.info("Aba %s: %d linha(s) extraída(s).", sheet, len(df))
        return df

    def extract_produtos(self) -> RawData:
        queries = self.config.queries or {}
        frames = {}
        for sheet, field in _SHEET_TO_FIELD.items():
            sql = (queries.get(sheet) or "").strip()
            if not sql:
                raise ExtractionError(
                    f"Aba '{sheet}': consulta SQL não informada.")
            frames[field] = self._run_sheet(sheet, sql)
        return RawData(**frames)

    def extract_clientes(self) -> ClientesData:
        sql = (self.config.clientes_query or "").strip()
        if not sql:
            raise ExtractionError("Consulta SQL de clientes não informada.")
        df = self.q(sql)
        required = set(schema.CLIENTES_REQUIRED)
        missing = sorted(required - set(df.columns))
        if missing:
            raise ExtractionError(
                "Clientes: a consulta não retornou coluna(s) "
                f"obrigatória(s): {', '.join(missing)}")
        self.log.info("Clientes: %d linha(s) extraída(s).", len(df))
        return ClientesData(clientes=df)
