# -*- coding: utf-8 -*-
"""
Registro plugável de operações.

Para adicionar uma operação nova: crie o módulo, subclasse Operation e
chame register(MinhaOperacao()) no fim do arquivo — depois basta importar
o módulo aqui embaixo. Rotas e frontend se adaptam sozinhos.
"""
from planilhas.operations.base import (  # noqa: F401  (reexport)
    InputSpec, Operation, OperationContext, OperationResult, OutputFile)

_REGISTRY: dict = {}


def register(op: Operation) -> Operation:
    if not op.name:
        raise ValueError("Operação sem 'name'.")
    if op.name in _REGISTRY:
        raise ValueError(f"Operação duplicada: {op.name}")
    _REGISTRY[op.name] = op
    return op


def get(name: str) -> Operation | None:
    return _REGISTRY.get(name)


def all_specs() -> list:
    return [op.spec() for op in _REGISTRY.values()]


from planilhas.operations import replace_by_id  # noqa: E402,F401
