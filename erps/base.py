# -*- coding: utf-8 -*-
"""
Contrato formal entre extração e o resto do pipeline.

- RawData / ClientesData: transporte tipado (DataFrames com colunas já no
  nome de DESTINO do NovoAvanço — o extractor faz o mapeamento origem->destino).
- Extractor (ABC): base de todos os ERPs, com capacidades declaradas.
  A UI/CLI consulta `capabilities` ANTES de rodar — nada de no-op silencioso.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

import pandas as pd

from core import db, schema
from core.config import RunConfig
from core.errors import NotSupported


def _empty(cols: list[str]) -> pd.DataFrame:
    return pd.DataFrame(columns=cols)


@dataclass
class RawData:
    """Dados brutos de PRODUTOS, um DataFrame por aba (colunas de destino)."""
    produtos: pd.DataFrame
    eans: pd.DataFrame
    precos: pd.DataFrame
    classificacao: pd.DataFrame
    fiscais: pd.DataFrame
    # Produtos que tiveram o código renumerado pelo próprio extractor
    # (colunas: codigoOriginal, novoCodigoProduto, descricao)
    codigos_alterados: pd.DataFrame = field(
        default_factory=lambda: _empty(schema.COLS_ALTERADOS))

    def __post_init__(self):
        # normaliza aliases de coluna em todos os frames
        for name in ("produtos", "eans", "precos", "classificacao", "fiscais"):
            setattr(self, name, schema.canonicalize_columns(getattr(self, name)))


@dataclass
class ClientesData:
    """Dados brutos de CLIENTES/FORNECEDORES (colunas de destino)."""
    clientes: pd.DataFrame
    autorizados: pd.DataFrame = field(
        default_factory=lambda: _empty(schema.COLS_AUTORIZADOS))


class Extractor(ABC):
    """Base de todos os extractors.

    Subclasses declaram:
      name          — identificador (ex.: "linear")
      label         — nome exibido na interface
      dbtypes       — tipos de banco aceitos (informativo p/ interface)
      capabilities  — subconjunto de {"produtos", "clientes", "fornecedores"}
    """
    name: str = ""
    label: str = ""
    dbtypes: tuple = ("mysql",)
    capabilities: frozenset = frozenset({"produtos"})

    def __init__(self, engine, config: RunConfig, logger=None):
        self.engine = engine
        self.config = config
        import logging
        self.log = logger or logging.getLogger(f"erp.{self.name or 'extractor'}")

    # ---- helpers comuns ---------------------------------------------------- #
    def q(self, sql: str, params: dict | None = None,
          engine=None) -> pd.DataFrame:
        """Executa SELECT (com streaming) e devolve DataFrame."""
        return db.run_query_df(engine or self.engine, sql, params)

    # ---- contrato ----------------------------------------------------------- #
    @abstractmethod
    def extract_produtos(self) -> RawData:
        """Extrai as 5 abas de produtos com colunas no nome de destino."""

    def extract_clientes(self) -> ClientesData:
        raise NotSupported(
            f"O ERP '{self.label or self.name}' não suporta extração de "
            "clientes.")

    def extract_fornecedores(self) -> ClientesData:
        """Mesmo layout de ClientesData — a planilha de fornecedores é igual
        à de clientes, só sai em arquivo separado."""
        raise NotSupported(
            f"O ERP '{self.label or self.name}' não suporta extração de "
            "fornecedores.")

    @classmethod
    def info(cls) -> dict:
        return {
            "name": cls.name,
            "label": cls.label,
            "dbtypes": list(cls.dbtypes),
            "capabilities": sorted(cls.capabilities),
        }
