# -*- coding: utf-8 -*-
"""
Contrato de uma operação em massa.

Uma operação declara o que precisa (planilhas de entrada + campos de
configuração) e implementa run(). O frontend monta o formulário a partir
dessa declaração, então adicionar uma operação nova (deduplicação por
chave, validação de formato, normalização de texto...) é escrever uma
classe e registrá-la — sem tocar em rota, template ou JavaScript.
"""
from dataclasses import dataclass, field
from typing import Callable

import pandas as pd

# Tipos de campo que o frontend sabe renderizar sozinho:
#   column  select com as colunas de um dataset (usa "dataset": <role>)
#   bool    checkbox
#   text    input de texto
#   select  select com "options": [{"value","label"}]
#   rules   lista dinâmica de pares coluna-destino → coluna-origem
FIELD_TYPES = ("column", "bool", "text", "select", "rules")


@dataclass
class InputSpec:
    """Uma planilha de entrada exigida pela operação."""
    role: str
    label: str
    help: str = ""
    required: bool = True

    def to_dict(self) -> dict:
        return {"role": self.role, "label": self.label, "help": self.help,
                "required": self.required}


@dataclass
class OutputFile:
    """Arquivo gerado pela operação, servido depois pela rota de download."""
    key: str
    filename: str
    mimetype: str
    data: bytes
    label: str = ""

    def to_dict(self) -> dict:
        return {"key": self.key, "filename": self.filename,
                "label": self.label or self.filename,
                "size": len(self.data)}


@dataclass
class OperationResult:
    """Resultado de uma execução: números, avisos, prévia e arquivos."""
    stats: list = field(default_factory=list)      # [{"label","value","tone"}]
    warnings: list = field(default_factory=list)
    changes: list = field(default_factory=list)    # prévia de/para
    changes_total: int = 0
    files: list = field(default_factory=list)      # [OutputFile]
    history: dict = field(default_factory=dict)    # o que gravar no log

    def to_dict(self) -> dict:
        return {"stats": self.stats, "warnings": self.warnings,
                "changes": self.changes, "changes_total": self.changes_total,
                "files": [f.to_dict() for f in self.files]}


@dataclass
class OperationContext:
    """Tudo que run() recebe."""
    datasets: dict          # {role: Dataset}
    params: dict
    log: Callable[[str], None] = lambda msg: None

    def df(self, role: str) -> pd.DataFrame:
        return self.datasets[role].df


class Operation:
    """Classe-base. Subclasse, preencha os atributos e implemente run()."""

    name: str = ""
    label: str = ""
    description: str = ""
    inputs: list = []       # [InputSpec]
    fields: list = []       # [dict] conforme FIELD_TYPES

    def spec(self) -> dict:
        return {
            "name": self.name,
            "label": self.label,
            "description": self.description,
            "inputs": [i.to_dict() for i in self.inputs],
            "fields": self.fields,
        }

    def validate(self, ctx: OperationContext) -> list:
        """Devolve a lista de erros de configuração (vazia = pode rodar)."""
        erros = []
        for spec in self.inputs:
            if spec.required and spec.role not in ctx.datasets:
                erros.append(f"Falta a planilha: {spec.label}.")
        return erros

    def run(self, ctx: OperationContext) -> OperationResult:
        raise NotImplementedError
