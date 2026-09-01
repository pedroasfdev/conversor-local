# -*- coding: utf-8 -*-
"""
Armazenamento temporário dos arquivos enviados — em memória.

Cada upload vira um Dataset: os bytes originais (para poder reparsear
com outra aba/separador sem reenviar) e o DataFrame já carregado.
Nada vai para disco. Como a RAM é o limite, há TTL e teto de datasets
vivos, com descarte do mais antigo.
"""
import threading
import time
import uuid
from dataclasses import dataclass, field

import pandas as pd

TTL_SECONDS = 2 * 3600      # dataset ocioso por 2h é descartado
MAX_DATASETS = 12           # teto de arquivos vivos ao mesmo tempo


@dataclass
class Dataset:
    """Um arquivo enviado, já carregado em DataFrame."""
    id: str
    filename: str
    kind: str                      # excel | excel_legacy | csv | ods
    raw: bytes                     # original, para reparsear
    df: pd.DataFrame
    sheets: list = field(default_factory=list)   # abas disponíveis (Excel/ODS)
    sheet: str = ""                              # aba em uso
    sep: str = ""                                # separador (CSV)
    encoding: str = ""                           # encoding (CSV)
    profile: list = field(default_factory=list)  # perfil por coluna
    ts: float = field(default_factory=time.time)

    @property
    def columns(self) -> list:
        return [str(c) for c in self.df.columns]

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "filename": self.filename,
            "kind": self.kind,
            "sheets": self.sheets,
            "sheet": self.sheet,
            "sep": self.sep,
            "encoding": self.encoding,
            "total_rows": int(len(self.df)),
            "total_columns": int(len(self.df.columns)),
            "columns": self.columns,
            "profile": self.profile,
        }


class DatasetStore:
    """Dict global protegido por lock, com coleta por TTL e por teto."""

    def __init__(self):
        self._items: dict[str, Dataset] = {}
        self._lock = threading.Lock()

    def _gc_locked(self):
        now = time.time()
        for did in [d for d, v in self._items.items()
                    if now - v.ts > TTL_SECONDS]:
            self._items.pop(did, None)
        while len(self._items) > MAX_DATASETS:
            oldest = min(self._items.values(), key=lambda d: d.ts)
            self._items.pop(oldest.id, None)

    def put(self, ds: Dataset) -> Dataset:
        with self._lock:
            self._items[ds.id] = ds
            self._gc_locked()
        return ds

    def get(self, dataset_id: str) -> Dataset | None:
        with self._lock:
            ds = self._items.get(dataset_id)
            if ds is not None:
                ds.ts = time.time()      # acesso renova o TTL
            return ds

    def drop(self, dataset_id: str) -> bool:
        with self._lock:
            return self._items.pop(dataset_id, None) is not None

    def list(self) -> list:
        with self._lock:
            self._gc_locked()
            return [d.to_dict() for d in
                    sorted(self._items.values(), key=lambda d: d.ts,
                           reverse=True)]


STORE = DatasetStore()


def new_id() -> str:
    return uuid.uuid4().hex[:12]
