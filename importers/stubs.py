"""Local stand-ins for the services this mapper depends on.

The CRM company API, the committed contract ledger and the import batch
repository are integration points owned by other work orders. This module
keeps an in-memory / JSON backed implementation of all three so the mapper
runs today; README documents how to swap in the real clients.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

from importers.base import BatchRef, CompanyRef, ContractRef, normalize_identifier, normalize_key


class CompanyRegistry:
    """CompanyAPI stand-in: name to company id, case and Space normalised."""

    def __init__(self, companies: Iterable[CompanyRef] = ()):
        self._by_key = {normalize_key(item.name): item for item in companies}

    @classmethod
    def from_json(cls, path) -> "CompanyRegistry":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(CompanyRef(**item) for item in data)

    def find_by_name(self, name) -> CompanyRef | None:
        if not name:
            return None
        return self._by_key.get(normalize_key(name))

    def __len__(self) -> int:
        return len(self._by_key)


class ContractRegistry:
    """ContractAPI stand-in: contract number to contract id and subject."""

    def __init__(self, contracts: Iterable[ContractRef] = ()):
        self._by_key = {normalize_identifier(item.contract_no): item for item in contracts}

    @classmethod
    def from_json(cls, path) -> "ContractRegistry":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(ContractRef(**item) for item in data)

    def find_by_no(self, contract_no) -> ContractRef | None:
        key = normalize_identifier(contract_no)
        if key is None:
            return None
        return self._by_key.get(key)

    def __len__(self) -> int:
        return len(self._by_key)


class BatchRegistry:
    """BatchRepository stand-in: only a committed batch opens the gate."""

    def __init__(self, batches: Iterable[BatchRef] = ()):
        self._by_source = {item.source_type: item for item in batches}

    @classmethod
    def from_json(cls, path) -> "BatchRegistry":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        items = data if isinstance(data, list) else [data]
        return cls(BatchRef(**item) for item in items)

    @classmethod
    def empty(cls) -> "BatchRegistry":
        return cls()

    def committed_batch(self, source_type) -> BatchRef | None:
        item = self._by_source.get(source_type)
        if item is None or item.status != "committed":
            return None
        return item