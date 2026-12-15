"""Commands for running Hiraku Studio."""

from __future__ import annotations

import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from importlib.util import find_spec

import click


@click.command("studio")
@click.option("--port", type=click.IntRange(1, 65535), default=8000, show_default=True)
def studio_command(port: int) -> None:
    """Start Studio to create or open local Hiraku projects."""
    missing = [name for name in ("fastapi", "uvicorn") if find_spec(name) is None]
    if missing:
        raise click.ClickException(
            "Hiraku Studio dependencies are missing. Install them with "
            "`uv tool install 'hiraku[studio]'` (or `pip install 'hiraku[studio]'`)."
        )

    env = os.environ.copy()
    env.pop("HIRAKU_STUDIO_PROJECT_PATH", None)
    url = f"http://127.0.0.1:{port}"
    process = None
    try:
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "hiraku.studio.server:create_app",
                "--factory",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            env=env,
        )
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise click.ClickException("Hiraku Studio API stopped during startup.")
            try:
                with urllib.request.urlopen(f"{url}/health", timeout=0.25):
                    break
            except (OSError, urllib.error.URLError):
                time.sleep(0.1)
        else:
            raise click.ClickException("Hiraku Studio API did not become ready.")
        click.echo(f"Hiraku Studio: {url}")
        webbrowser.open(url)
        if process.wait():
            raise click.ClickException("Hiraku Studio API stopped unexpectedly.")
    except KeyboardInterrupt:
        pass
    except OSError as exc:
        raise click.ClickException(f"Could not start Hiraku Studio: {exc}") from exc
    finally:
        if process is not None:
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
