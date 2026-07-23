# -*- coding: utf-8 -*-
"""Exceções de domínio do conversor. Erros nunca são silenciosos."""


class ConversionError(Exception):
    """Base de todos os erros do conversor."""


class ConnectionFailed(ConversionError):
    """Falha ao conectar ou executar consulta no banco de origem."""


class ExtractionError(ConversionError):
    """Extractor não conseguiu produzir os dados esperados."""


class NotSupported(ConversionError):
    """O extractor não possui a capacidade solicitada (ex.: clientes)."""


class SqlNotAllowed(ConversionError):
    """SQL rejeitado pela guarda (apenas SELECT/WITH são permitidos)."""


class ValidationFailed(ConversionError):
    """Validação de conteúdo encontrou erros críticos."""

    def __init__(self, errors: list[str], warnings: list[str] | None = None):
        self.errors = errors
        self.warnings = warnings or []
        super().__init__(
            f"{len(errors)} erro(s) crítico(s) de validação:\n" + "\n".join(errors)
        )
