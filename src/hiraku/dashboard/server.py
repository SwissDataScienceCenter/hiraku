"""Compose the records publication with Marimo's normal run command."""

from __future__ import annotations

import os
from mimetypes import guess_type

from marimo._cli.cli import main
from marimo._server.registry import MIDDLEWARE_REGISTRY
from starlette.middleware import Middleware
from starlette.responses import FileResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from ..errors import RecordNotFoundError, ValidationError
from ..project import Project
from ..record import Vault


class RecordPublication:
    def __init__(self, app: ASGIApp, *, prefix: str, vault: Vault) -> None:
        self.app = app
        self.prefix = prefix
        self.vault = vault

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "")
        if scope["type"] != "http" or not path.startswith(self.prefix):
            await self.app(scope, receive, send)
            return

        if "read" not in scope["auth"].scopes:
            response = Response(status_code=403)
        elif scope["method"] not in {"GET", "HEAD"}:
            response = Response(status_code=405, headers={"Allow": "GET, HEAD"})
        else:
            response = self.file_response(path.removeprefix(self.prefix))
        await response(scope, receive, send)

    def file_response(self, relative_path: str) -> Response:
        try:
            record = self.vault.file_path(relative_path)
            path = self.vault.published_file(
                record.relative_to(self.vault.root).as_posix()
            )
            media_type = "text/markdown"
        except (RecordNotFoundError, ValidationError, OSError, RuntimeError):
            try:
                path = self.vault.published_file(relative_path)
            except RecordNotFoundError:
                return Response(status_code=404)
            media_type, encoding = guess_type(relative_path)
            if not media_type or encoding or not media_type.startswith("image/"):
                media_type = (
                    "text/markdown"
                    if relative_path.lower().endswith(".md")
                    else "application/octet-stream"
                )

        return FileResponse(
            path,
            media_type=media_type,
            headers={
                # The Studio presentation runs in an opaque-origin iframe.
                "Access-Control-Allow-Origin": "null",
                "Cache-Control": "no-cache",
                "Content-Security-Policy": "sandbox; default-src 'none'",
                "X-Content-Type-Options": "nosniff",
            },
            filename=path.name if media_type == "application/octet-stream" else None,
        )


if __name__ == "__main__":
    MIDDLEWARE_REGISTRY.register(
        "hiraku-records",
        Middleware(
            RecordPublication,
            vault=Project.discover(os.environ["HIRAKU_PROJECT_ROOT"]).vault,
            prefix=os.environ["HIRAKU_DASHBOARD_RECORDS_URL"],
        ),
    )
    main(prog_name="marimo")
