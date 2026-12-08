"""Storage contracts for filesystem and remotely managed scientific projects."""

from __future__ import annotations

from typing import Any, Protocol

from .record import Record, RecordUpdate


class RecordStore(Protocol):
    """Record operations shared by local and collaborative vaults."""

    def load(self, record_id: str) -> Record: ...

    def list(self) -> list[Record]: ...

    def create(self, id: str, **fields: Any) -> Record: ...

    def save(self, record: Record, *, overwrite: bool = False) -> Any: ...

    def update(self, record: Record, patch: RecordUpdate) -> Record: ...

    def delete(self, record_id: str) -> None: ...

    def validate(self) -> None: ...
