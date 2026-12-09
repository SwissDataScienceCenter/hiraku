"""Submit and refresh compute jobs independently of ACP agent sessions."""

from __future__ import annotations

import json
import logging
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from .api_events import add_project_event
from .database import JobRow, ProjectRow

logger = logging.getLogger(__name__)


def _execute_job(task: dict, root):
    from filelock import FileLock

    from ..io import atomic_write
    from ..job import prepare_job, submit_job
    from ..project import Project

    project = Project.discover(root)
    spool = project.hiraku_dir / "studio" / "tasks" / f"{task['id']}.json"
    spool.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(spool.with_suffix(".lock"))):
        if spool.exists():
            previous = json.loads(spool.read_text(encoding="utf-8"))
            if previous.get("state") == "submitted":
                return previous["result"]
            return {
                "state": "FAILED",
                "error": (
                    "Studio restarted while submitting; inspect local job history "
                    "before retrying."
                ),
            }
        atomic_write(spool, json.dumps({"state": "submitting"}))
        payload = task["payload"]
        job = prepare_job(
            payload["command"],
            project=project,
            record_id=payload.get("record_id"),
            directory=Path(payload["directory"]) if payload.get("directory") else root,
        )
        try:
            submission = submit_job(job, project=project, executor=payload["executor"])
        except Exception as exc:
            result = {"state": "FAILED", "error": str(exc)}
        else:
            result = {
                "state": submission.status.state,
                "hiraku_job_id": submission.id,
                "native_id": submission.native_id,
                "executor": submission.executor,
                "status": submission.status.model_dump(mode="json"),
                "logs": submission.logs(project),
            }
        atomic_write(
            spool,
            json.dumps({"state": "submitted", "result": result}, default=str),
        )
        return result


class JobManager:
    def __init__(self, sessions: sessionmaker) -> None:
        self.sessions = sessions
        self._active: set[str] = set()
        self._lock = threading.Lock()

    def submit(self, job_id: str) -> None:
        with self._lock:
            if job_id in self._active:
                return
            self._active.add(job_id)
        threading.Thread(target=self._run, args=(job_id,), daemon=True).start()

    def recover(self) -> None:
        with self.sessions() as db:
            ids = db.scalars(
                select(JobRow.id).where(
                    JobRow.state.in_(["QUEUED", "DISPATCHED", "ACTIVE", "RUNNING"])
                )
            )
            for job_id in ids:
                self.submit(job_id)

    def _run(self, job_id: str) -> None:
        try:
            self._run_job(job_id)
        except Exception:
            logger.exception("Could not manage compute job %s", job_id)
        finally:
            with self._lock:
                self._active.discard(job_id)

    def _run_job(self, job_id: str) -> None:
        from ..job import Submission
        from ..project import Project

        with self.sessions() as db:
            row = db.get(JobRow, job_id)
            if row is None:
                return
            project_row = db.get(ProjectRow, row.project_id)
            if project_row is None:
                return
            project = Project.discover(project_row.root_path)
            result = json.loads(row.payload_json).get("result", {})
            local_id = result.get("hiraku_job_id")
            if not local_id:
                row.state = "DISPATCHED"
                db.commit()

        if not local_id:
            try:
                result = _execute_job(
                    {"id": job_id, "payload": json.loads(row.payload_json)},
                    project.root,
                )
            except Exception as exc:
                result = {"state": "FAILED", "error": str(exc)}
            with self.sessions() as db:
                row = db.get(JobRow, job_id)
                if row is None:
                    return
                row.state = result.pop("state", "FAILED")
                row.payload_json = json.dumps(
                    {**json.loads(row.payload_json), "result": result}, default=str
                )
                row.updated_at = datetime.now(UTC)
                add_project_event(
                    db,
                    row.project_id,
                    "job.updated",
                    {"job_id": row.id, "state": row.state},
                )
                db.commit()
            local_id = result.get("hiraku_job_id")
        if not local_id:
            return

        while True:
            with self.sessions() as db:
                row = db.get(JobRow, job_id)
                if row is None or row.state not in {
                    "ACTIVE",
                    "RUNNING",
                    "QUEUED",
                    "DISPATCHED",
                }:
                    return
                result = json.loads(row.payload_json).get("result", {})
                project_row = db.get(ProjectRow, row.project_id)
                if project_row is None:
                    return
                project = Project.discover(project_row.root_path)
            try:
                submission = Submission.load(project, local_id)
                submission.refresh(project)
                result = {
                    **result,
                    "status": submission.status.model_dump(mode="json"),
                    "logs": submission.logs(project),
                }
                state = submission.status.state
            except (OSError, ValueError, KeyError):
                return
            with self.sessions() as db:
                row = db.get(JobRow, job_id)
                if row is None:
                    return
                row.state = state
                row.payload_json = json.dumps(
                    {**json.loads(row.payload_json), "result": result}, default=str
                )
                row.updated_at = datetime.now(UTC)
                add_project_event(
                    db,
                    row.project_id,
                    "job.updated",
                    {"job_id": row.id, "state": row.state},
                )
                db.commit()
            if state not in {"QUEUED", "DISPATCHED", "ACTIVE", "RUNNING"}:
                return
            time.sleep(3)
