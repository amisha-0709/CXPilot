"""Connector interface: every review source returns records in the unified schema.

Live connectors (e.g. Trustpilot) implement the same interface. Records go
through the same load -> embed -> tag path as CSV imports
(backend.services.ingest.ingest_records).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Protocol


@dataclass
class ConnectorBatch:
    source: str
    products: list[dict] = field(default_factory=list)
    reviews: list[dict] = field(default_factory=list)
    notes: dict = field(default_factory=dict)


class Connector(Protocol):
    name: str

    def fetch(self, workspace_id: str, *, since: date, until: date, import_batch_id: str) -> ConnectorBatch: ...
