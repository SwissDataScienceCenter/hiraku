"""HTTP-backed record store for collaborative projects."""

from __future__ import annotations

import json
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from ..errors import RecordExistsError, RecordNotFoundError, ValidationError
from ..record import Record, RecordUpdate


class RemoteVault:
    """Use the Studio API for shared records while retaining Hiraku Record types."""

    def __init__(self, api_url: str, project_id: str, token: str) -> None:
        self.base_url = (
            f"{api_url.rstrip('/')}/api/v1/runner/projects/{quote(project_id, safe='')}"
        )
        self.token = token
        self._revisions: dict[str, str] = {}

    def load(self, record_id: str) -> Record:
        data, revision = self._request("GET", f"/records/{quote(record_id, safe='/')}")
        self._revisions[record_id] = revision or ""
        return self._record(data)

    def list(self) -> list[Record]:
        rows, _ = self._request("GET", "/records")
        return [self._record(row) for row in rows]

    def create(self, id: str, **fields: object) -> Record:
        record = Record(id=id, **fields)
        self.save(record)
        return record

    def save(self, record: Record, *, overwrite: bool = False) -> Record:
        revision = self._revisions.get(record.id)
        if revision is None:
            try:
                _, revision = self._request(
                    "GET", f"/records/{quote(record.id, safe='/')}"
                )
            except RecordNotFoundError:
                revision = None
        if revision and not overwrite:
            raise RecordExistsError(f"Record already exists: {record.id}")
        headers = {"If-Match": revision} if revision else {}
        data, etag = self._request(
            "PUT",
            f"/records/{quote(record.id, safe='/')}",
            body={**record.metadata, "markdown": str(record.markdown)},
            headers=headers,
        )
        if etag:
            self._revisions[record.id] = etag
        return self._record(data)

    def update(self, record: Record, patch: RecordUpdate) -> Record:
        changes = patch.model_dump(exclude_unset=True)
        markdown = changes.pop("markdown", None)
        values = record.model_dump(include=record.model_fields_set)
        values.update(changes)
        if markdown is not None:
            values["markdown"] = markdown
        updated = Record.model_validate(values)
        return self.save(updated, overwrite=True)

    def delete(self, record_id: str) -> None:
        revision = self._revisions.get(record_id)
        if revision is None:
            self.load(record_id)
            revision = self._revisions[record_id]
        self._request(
            "DELETE",
            f"/records/{quote(record_id, safe='/')}",
            headers={"If-Match": revision},
        )
        self._revisions.pop(record_id, None)

    def validate(self) -> None:
        records = self.list()
        paths = {record.id for record in records}
        for record in records:
            if record.parent_id is not None and record.parent_id not in paths:
                raise ValidationError(f"Missing parent record {record.parent_id!r}")
            if any(path not in paths for path in record.related_to):
                raise ValidationError(
                    f"Record {record.id!r} has a missing related record"
                )

    @staticmethod
    def _record(data: dict) -> Record:
        for key in ("revision", "updated_at", "author_id"):
            data.pop(key, None)
        return Record.model_validate(data)

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: dict | None = None,
        headers: dict[str, str] | None = None,
    ):
        request = Request(
            f"{self.base_url}{path}",
            data=json.dumps(body).encode() if body is not None else None,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
                **(headers or {}),
            },
            method=method,
        )
        try:
            with urlopen(request, timeout=30) as response:
                data = json.loads(response.read()) if response.status != 204 else None
                etag = response.headers.get("ETag")
                return data, etag
        except HTTPError as exc:
            detail = exc.read().decode(errors="replace")
            if exc.code == 404:
                raise RecordNotFoundError(
                    detail or f"Record not found: {path}"
                ) from exc
            if exc.code == 403 and (
                "Runner is not registered to this project" in detail
            ):
                raise ValidationError(
                    "Runner token belongs to a different Studio project. "
                    "Create a runner in the target project and retry with its token."
                ) from exc
            if exc.code in {409, 412}:
                raise ValidationError(
                    "Record changed since it was loaded; reload and reconcile"
                ) from exc
            raise ValidationError(
                f"Studio record request failed ({exc.code}): {detail}"
            ) from exc
        except URLError as exc:
            raise ValidationError(f"Studio API unavailable: {exc.reason}") from exc
