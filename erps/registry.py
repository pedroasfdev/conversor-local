# -*- coding: utf-8 -*-
"""
Registro de extractors. Adicionar um ERP = criar um módulo em erps/ com
@register — nenhum outro arquivo precisa ser editado.
"""
from core.errors import ExtractionError

_REGISTRY: dict = {}


def register(cls):
    """Decorator: registra a classe de extractor pelo seu `name`."""
    if not cls.name:
        raise ValueError(f"Extractor sem `name`: {cls}")
    _REGISTRY[cls.name] = cls
    return cls


def get(name: str):
    _load_builtin()
    try:
        return _REGISTRY[name]
    except KeyError:
        known = ", ".join(sorted(_REGISTRY))
        raise ExtractionError(
            f"ERP desconhecido: '{name}'. Registrados: {known}") from None


def all_infos() -> list[dict]:
    _load_builtin()
    infos = [cls.info() for cls in _REGISTRY.values()]
    # genérico primeiro, resto em ordem alfabética
    infos.sort(key=lambda i: (i["name"] != "generic", i["label"].lower()))
    return infos


_loaded = False


def _load_builtin():
    """Importa os módulos de erps/ uma única vez (auto-registro)."""
    global _loaded
    if _loaded:
        return
    _loaded = True
    import importlib
    import pkgutil

    import erps
    for mod in pkgutil.iter_modules(erps.__path__):
        if mod.name in ("base", "registry", "synonyms"):
            continue
        importlib.import_module(f"erps.{mod.name}")
