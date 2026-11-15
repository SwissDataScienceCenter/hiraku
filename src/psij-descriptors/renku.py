"""PSI/J executor calling the Renku data services API with OAuth2 device login."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shlex
import time
import weakref
from threading import Thread
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit, urlunsplit
from urllib.request import Request, urlopen

from packaging.version import Version
from psij import (
    InvalidJobException,
    Job,
    JobExecutor,
    JobExecutorConfig,
    JobState,
    JobStatus,
    SubmitException,
)
from psij.descriptor import Descriptor

from hiraku.auth import RenkuAuth
from hiraku.errors import AuthenticationError

logger = logging.getLogger(__name__)

DEFAULT_CLIENT_ID = "renku-cli"
HTTP_TIMEOUT = 20


def _request_json(
    url: str,
    *,
    data: bytes | None = None,
    token: str | None = None,
    method: str | None = None,
    body: Any = None,
    accept_errors: bool = False,
) -> Any:
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    request = Request(url, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=HTTP_TIMEOUT) as response:  # noqa: S310
            payload = response.read()
    except HTTPError as exc:
        payload = exc.read()
        if not accept_errors:
            try:
                detail = json.loads(payload)["error"]["message"]
            except (ValueError, KeyError, TypeError):
                detail = payload.decode(errors="replace")[:200]
            raise SubmitException(f"Renku API {exc.code}: {detail}") from exc
    except (URLError, OSError) as exc:
        # A connect timeout arrives wrapped in URLError, a read timeout bare.
        if isinstance(exc, TimeoutError) or isinstance(
            getattr(exc, "reason", None), TimeoutError
        ):
            logger.warning("Renku request timed out after %ss: %s", HTTP_TIMEOUT, url)
            raise SubmitException(
                f"Renku did not answer within {HTTP_TIMEOUT}s: {url}"
            ) from exc
        raise SubmitException(f"Cannot reach Renku at {url}: {exc}") from exc
    return json.loads(payload) if payload else None


class RenkuJobExecutor(JobExecutor):
    """Submit and observe Renku jobs through the data services API.

    The executor URL names the deployment and project. ``RENKU_CLIENT_ID`` and
    ``RENKU_OIDC_ISSUER`` override the device-flow client and identity provider.

    Invoked like:
    hiraku job submit --executor renku \
        --executor-url https://renkulab.io/p/namespace/project \
        --custom-attribute renku.launcher LAUNCHER_ID -- python train.py
    """

    poll_interval = 2.0

    def __init__(
        self,
        url: str | None = None,
        config: JobExecutorConfig | None = None,
    ) -> None:
        target = urlsplit(url or "")
        parts = target.path.removeprefix("/p/").strip("/").split("/")
        if (
            target.scheme not in ("http", "https")
            or not target.netloc
            or not target.path.startswith("/p/")
            or len(parts) != 2
            or not all(parts)
        ):
            raise ValueError("Use a Renku /p/namespace/project URL")
        self._namespace, self._slug = parts
        self._base_url = urlunsplit((target.scheme, target.netloc, "", "", ""))
        self._api_url = f"{self._base_url}/api/data"
        self._oidc_issuer = (
            os.environ.get("RENKU_OIDC_ISSUER") or f"{self._base_url}/auth/realms/Renku"
        )
        self._client_id = os.environ.get("RENKU_CLIENT_ID", DEFAULT_CLIENT_ID)
        self._auth = RenkuAuth(
            self._base_url, issuer=self._oidc_issuer, client_id=self._client_id
        )
        self._project_id: str | None = None
        super().__init__(url, config or JobExecutorConfig())

    @staticmethod
    def _attributes(job: Job) -> dict[str, Any]:
        return (
            dict(job.spec.attributes.custom_attributes or {})
            if (job.spec and job.spec.attributes)
            else {}
        )

    def _call(self, method: str, path: str, body: Any = None) -> Any:
        try:
            token = self._auth.token()
        except AuthenticationError as exc:
            raise SubmitException(str(exc)) from None
        return _request_json(
            f"{self._api_url}{path}",
            token=token,
            method=method,
            body=body,
        )

    def _project_identifier(self) -> str:
        if self._project_id is None:
            namespace = quote(self._namespace, safe="")
            slug = quote(self._slug, safe="")
            project = self._call("GET", f"/namespaces/{namespace}/projects/{slug}")
            self._project_id = project["id"]
        return self._project_id

    def submit(self, job: Job) -> None:
        attrs = self._attributes(job)
        if not attrs.get("renku.launcher"):
            raise InvalidJobException("Set the renku.launcher attribute")
        if job.spec and job.spec.resources is not None:
            raise InvalidJobException("Renku resources are configured by the launcher")
        spec = self._check_job(job)
        if spec.pre_launch or spec.post_launch or spec.launcher not in (None, "single"):
            raise InvalidJobException(
                "Renku does not support PSI/J launch/staging hooks"
            )
        if spec.stdin_path or spec.stdout_path or spec.stderr_path:
            raise InvalidJobException("Renku does not support PSI/J stream redirection")
        argv = [
            "env",
            *(f"{key}={value}" for key, value in (spec.environment or {}).items()),
            spec.executable,
            *(spec.arguments or []),
        ]
        if spec.directory:
            argv = [
                "sh",
                "-c",
                f"cd {shlex.quote(str(spec.directory))} && exec " + shlex.join(argv),
            ]
        launcher_id = str(attrs["renku.launcher"])
        launcher = self._call(
            "GET", f"/session_launchers/{quote(launcher_id, safe='')}"
        )
        if launcher["project_id"] != self._project_identifier():
            raise InvalidJobException("The launcher belongs to another Renku project")
        # The API accepts 4–20 lowercase alphanumeric/dash characters, not a UUID.
        submission_id = "h" + hashlib.sha256(job.id.encode()).hexdigest()[:19]
        result = self._call(
            "POST",
            "/sessions",
            {
                "launcher_id": launcher_id,
                "submission_id": submission_id,
                # Renku adds the buildpack launcher for code-built launchers itself.
                "job_command_override": argv[:1],
                "job_args_override": argv[1:],
            },
        )
        job._native_id = result["name"]
        self._set_job_status(job, self._status(result))
        self._observe(job)

    def list(self) -> list[str]:
        project_id = self._project_identifier()
        sessions = self._call("GET", "/sessions?session_type=non-interactive")
        return [item["name"] for item in sessions if item["project_id"] == project_id]

    def attach(self, job: Job, native_id: str) -> None:
        if job.status.state != JobState.NEW or job.executor is not None:
            raise InvalidJobException("Job must be new and unbound")
        status = self._lookup(native_id)
        job.executor = self
        job._native_id = native_id
        self._set_job_status(job, status)
        self._observe(job)

    @staticmethod
    def _status(result: dict[str, Any]) -> JobStatus:
        status = result["status"]
        states = {
            "starting": JobState.QUEUED,
            "running": JobState.ACTIVE,
            "stopping": JobState.ACTIVE,
            "succeeded": JobState.COMPLETED,
            "failed": JobState.FAILED,
            "hibernated": JobState.CANCELED,
        }
        state = states.get(status["state"])
        if state is None:
            raise SubmitException(f"Unknown Renku state: {status['state']}")
        # The API exposes final states, but not process exit codes.
        return JobStatus(state, message=status.get("message"))

    def _lookup(self, native_id: str) -> JobStatus:
        try:
            result = self._call("GET", f"/sessions/{quote(native_id, safe='')}")
        except SubmitException as exc:
            if "404" in str(exc):
                raise SubmitException(
                    f"Renku job {native_id!r} is unavailable"
                ) from exc
            raise
        if result["project_id"] != self._project_identifier():
            raise SubmitException("Renku job is unavailable in the configured project")
        return self._status(result)

    def _observe(self, job: Job) -> None:
        if not job.status.final:
            Thread(target=self._watch, args=(weakref.ref(job),), daemon=True).start()

    def _watch(self, reference: weakref.ReferenceType[Job]) -> None:
        while True:
            time.sleep(self.poll_interval)
            job = reference()
            if job is None or job.status.final:
                return
            try:
                self._set_job_status(job, self._lookup(job.native_id))
            except (SubmitException, KeyError, TypeError) as exc:
                logger.warning("Cannot observe Renku job %s: %s", job.native_id, exc)
            del job

    def cancel(self, job: Job) -> None:
        # Hibernating stops the job but keeps it (and its logs) until Renku culls
        # it; hibernating a finished job would turn its result into CANCELED.
        if job.status.final:
            return
        status = self._lookup(job.native_id)
        if status.final:
            self._set_job_status(job, status)
            return
        result = self._call(
            "PATCH",
            f"/sessions/{quote(job.native_id, safe='')}",
            {"state": "hibernated"},
        )
        self._set_job_status(job, self._status(result))


__PSI_J_EXECUTORS__ = [
    Descriptor(
        name="renku",
        version=Version("0.1.0"),
        cls="psij-descriptors.renku.RenkuJobExecutor",
    )
]
