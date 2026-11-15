"""Explicit remote login and noninteractive token renewal for job executors."""

from __future__ import annotations

import base64
import getpass
import hashlib
import json
import math
import os
import secrets
import sys
import tempfile
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Lock
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from filelock import FileLock, Timeout

from .errors import AuthenticationError

HTTP_TIMEOUT = 20
POLL_LOCK_TIMEOUT = 5
LOGIN_LOCK_TIMEOUT = 900
REPLACE_ATTEMPTS = 5
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise AuthenticationError("Authentication endpoint redirected unexpectedly")


_opener = build_opener(_NoRedirect())


def _request_json(
    url: str,
    *,
    body: dict | None = None,
    form: bool = False,
    accept_errors: bool = False,
) -> dict:
    if urlsplit(url).scheme != "https":
        raise AuthenticationError("Authentication endpoints must use HTTPS")
    headers = {"Accept": "application/json", "User-Agent": "hiraku-auth/0.1"}
    data = None
    if body is not None:
        data = (urlencode(body) if form else json.dumps(body)).encode()
        headers["Content-Type"] = (
            "application/x-www-form-urlencoded" if form else "application/json"
        )
    try:
        with _opener.open(
            Request(url, data=data, headers=headers), timeout=HTTP_TIMEOUT
        ) as r:
            payload = r.read()
    except HTTPError as exc:
        if accept_errors and exc.code in (400, 401):
            payload = exc.read()
        else:
            raise AuthenticationError(
                f"Authentication HTTP {exc.code} at {urlsplit(url).path}"
            ) from None
    except (URLError, OSError):
        raise AuthenticationError("Authentication endpoint is unavailable") from None
    try:
        result = json.loads(payload)
        if not isinstance(result, dict):
            raise ValueError
        return result
    except ValueError:
        raise AuthenticationError("Invalid authentication response") from None


def _origin(url: str) -> str:
    target = urlsplit(url)
    if (
        target.scheme != "https"
        or not target.netloc
        or target.username
        or target.password
    ):
        raise AuthenticationError("Use an HTTPS deployment URL without credentials")
    return urlunsplit((target.scheme, target.netloc, "", "", ""))


def _config_dir() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "hiraku"


def _read_private(path: Path) -> dict:
    try:
        if os.name == "posix" and path.stat().st_mode & 0o077:
            raise AuthenticationError(f"Credential file must be private: {path}")
        data = json.loads(path.read_text())
        if not isinstance(data, dict):
            raise ValueError
        return data
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        raise AuthenticationError(f"Cannot read credential file: {path}") from None


class OAuthSession:
    """Shared private cache and serialized refresh; only login() may interact."""

    provider: str

    def __init__(self, url: str, client_id: str, cache_key: str) -> None:
        self.url = _origin(url)
        self._client_id = client_id
        self._cache_key = cache_key
        self._endpoints: dict | None = None
        self._last_token: str | None = None

    def _cache_path(self) -> Path:
        return _config_dir() / f"{self.provider}-api-tokens.json"

    def _load(self) -> dict | None:
        cache = _read_private(self._cache_path())
        try:
            entry = cache[self._cache_key][self._client_id]
            if not isinstance(entry, dict):
                raise TypeError
            return entry
        except KeyError:
            return None
        except TypeError:
            raise AuthenticationError("Invalid cached authentication session") from None

    def _save(self, tokens: dict | None) -> None:
        path = self._cache_path()
        cache = _read_private(path)
        clients = cache.setdefault(self._cache_key, {})
        if not isinstance(clients, dict):
            raise AuthenticationError("Invalid cached authentication session")
        if tokens is None:
            clients.pop(self._client_id, None)
            if not clients:
                cache.pop(self._cache_key, None)
        else:
            clients[self._client_id] = tokens
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(
            prefix=f"{path.name}.", suffix=".tmp", dir=path.parent
        )
        temporary = Path(name)
        try:
            with os.fdopen(fd, "w") as stream:
                json.dump(cache, stream)
            for attempt in range(REPLACE_ATTEMPTS):
                try:
                    os.replace(temporary, path)
                    break
                except PermissionError:
                    if attempt == REPLACE_ATTEMPTS - 1:
                        raise
                    time.sleep(0.05)
        finally:
            temporary.unlink(missing_ok=True)

    def _lock(self, timeout: float) -> FileLock:
        path = self._cache_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        return FileLock(str(path) + ".lock", timeout=timeout)

    @staticmethod
    def _fresh(tokens: dict | None) -> bool:
        try:
            return bool(
                tokens
                and isinstance(tokens.get("access_token"), str)
                and tokens["access_token"]
                and float(tokens["expires_at"]) > time.time() + 30
            )
        except (ValueError, TypeError, KeyError):
            return False

    def _store(self, response: dict, previous: dict | None = None) -> str:
        try:
            token = response["access_token"]
            lifetime = float(response["expires_in"])
            if (
                not isinstance(token, str)
                or not token
                or not math.isfinite(lifetime)
                or lifetime <= 0
            ):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            raise AuthenticationError(
                "Token response is missing a valid token/expiry"
            ) from None
        tokens = {
            "access_token": token,
            "refresh_token": response.get(
                "refresh_token", (previous or {}).get("refresh_token")
            ),
            "expires_at": time.time() + lifetime,
        }
        self._save(tokens)
        self._last_token = token
        return token

    def _token_request(self, **fields: str) -> dict:
        return _request_json(
            self._discover()["token_endpoint"],
            body={"client_id": self._client_id, **fields},
            form=True,
            accept_errors=True,
        )

    def _refresh(self, tokens: dict) -> str | None:
        if not tokens.get("refresh_token"):
            return None
        response = self._token_request(
            grant_type="refresh_token", refresh_token=tokens["refresh_token"]
        )
        if response.get("error"):
            if response["error"] in ("invalid_grant", "invalid_token"):
                self._save(None)
                return None
            raise AuthenticationError("Session refresh failed; retry or log in again")
        return self._store(response, tokens)

    def token(self, *, renew: bool = False) -> str:
        tokens = self._load()
        if not renew and self._fresh(tokens):
            self._last_token = tokens["access_token"]
            return self._last_token
        try:
            with self._lock(POLL_LOCK_TIMEOUT):
                tokens = self._load()
                if self._fresh(tokens) and (
                    not renew or tokens["access_token"] != self._last_token
                ):
                    self._last_token = tokens["access_token"]
                    return self._last_token
                if tokens:
                    refreshed = self._refresh(tokens)
                    if refreshed:
                        return refreshed
                raise AuthenticationError(
                    f"Login required: hiraku auth login {self.provider} "
                    f"--url {self.url}"
                )
        except Timeout:
            raise AuthenticationError(
                "Another Hiraku process is updating this login"
            ) from None

    def login(
        self, *, remote: bool = False, port: int = 43121, timeout: int = 300
    ) -> None:
        if timeout <= 0 or not 1 <= port <= 65535:
            raise AuthenticationError(
                "Use a positive timeout and a valid callback port"
            )
        try:
            with self._lock(LOGIN_LOCK_TIMEOUT):
                self._store(self._login(remote=remote, port=port, timeout=timeout))
        except Timeout:
            raise AuthenticationError(
                "Another Hiraku process is updating this login"
            ) from None

    def status(self) -> dict[str, Any]:
        tokens = self._load()
        return {
            "provider": self.provider,
            "url": self.url,
            "state": "valid"
            if self._fresh(tokens)
            else "expired"
            if tokens
            else "logged_out",
            "expires_at": tokens.get("expires_at") if tokens else None,
            "refresh_available": bool(tokens and tokens.get("refresh_token")),
        }

    def logout(self) -> None:
        try:
            with self._lock(POLL_LOCK_TIMEOUT):
                self._save(None)
                self._last_token = None
        except Timeout:
            raise AuthenticationError(
                "Another Hiraku process is updating this login"
            ) from None

    def _discover(self) -> dict:
        raise NotImplementedError

    def _login(self, **kwargs) -> dict:
        raise NotImplementedError


class RenkuAuth(OAuthSession):
    """Renku device login; preserve the existing issuer/client cache layout."""

    provider = "renku"

    def __init__(
        self, url: str, *, client_id: str | None = None, issuer: str | None = None
    ):
        base = _origin(url)
        self._issuer = (
            issuer or os.environ.get("RENKU_OIDC_ISSUER") or f"{base}/auth/realms/Renku"
        ).rstrip("/")
        super().__init__(
            base,
            client_id or os.environ.get("RENKU_CLIENT_ID", "renku-cli"),
            self._issuer,
        )

    def _discover(self) -> dict:
        if self._endpoints is None:
            self._endpoints = _request_json(
                f"{self._issuer}/.well-known/openid-configuration"
            )
        return self._endpoints

    def _login(self, *, timeout: int, **kwargs) -> dict:
        endpoint = self._discover().get("device_authorization_endpoint")
        if not endpoint:
            raise AuthenticationError("Renku identity provider has no device login")
        device = _request_json(
            endpoint, body={"client_id": self._client_id, "scope": "openid"}, form=True
        )
        verification_url = (
            device.get("verification_uri_complete") or device["verification_uri"]
        )
        print(
            f"Authorize Renku access at {verification_url} "
            f"(code: {device['user_code']})",
            file=sys.stderr,
            flush=True,
        )
        interval = max(1, int(device.get("interval", 5)))
        deadline = time.monotonic() + min(
            timeout, int(device.get("expires_in", timeout))
        )
        while time.monotonic() < deadline:
            time.sleep(min(interval, max(0, deadline - time.monotonic())))
            if time.monotonic() >= deadline:
                break
            response = self._token_request(
                grant_type=DEVICE_GRANT, device_code=device["device_code"]
            )
            error = response.get("error")
            if error is None:
                return response
            if error == "slow_down":
                interval += 5
            elif error != "authorization_pending":
                raise AuthenticationError("Renku login was rejected or expired")
        raise AuthenticationError("Renku login timed out")


def _browser_code(
    url: str, state: str, *, remote: bool, port: int, timeout: int
) -> str:
    if remote:
        print("Open this URL in your browser:\n" + url, file=sys.stderr, flush=True)
        supplied = getpass.getpass(
            "Paste the displayed code (or full redirect URL): "
        ).strip()
        if supplied.startswith("https://"):
            parsed = urlsplit(supplied)
            values = parse_qs(parsed.query or parsed.fragment)
            if values.get("state") != [state] or "error" in values:
                raise AuthenticationError(
                    "OAuth state mismatch or authorization rejected"
                )
            supplied = values.get("code", [""])[0]
        if not supplied or any(c.isspace() for c in supplied):
            raise AuthenticationError("Expected the code displayed by RunAI")
        return supplied
    result = {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            parsed = urlsplit(self.path)
            values = parse_qs(parsed.query)
            if parsed.path != "/callback":
                self.send_error(404)
                return
            if values.get("state") != [state]:
                self.send_error(400, "Invalid OAuth state")
                return
            if "error" in values:
                result["error"] = True
            elif len(values.get("code", [])) == 1:
                result["code"] = values["code"][0]
            else:
                self.send_error(400, "Missing authorization code")
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(b"Return to the terminal for the login result.\n")

    with HTTPServer(("127.0.0.1", port), Callback) as server:
        server.timeout = 1
        print("Open this URL in your browser:\n" + url, file=sys.stderr, flush=True)
        webbrowser.open(url)
        deadline = time.monotonic() + timeout
        while not result and time.monotonic() < deadline:
            server.handle_request()
    if result.get("error"):
        raise AuthenticationError("Browser authorization was rejected")
    if not result:
        raise AuthenticationError(
            "Login timed out; use --remote or forward the callback port"
        )
    return result["code"]


class AccessKeyAuth:
    """Optional RunAI access keys for unattended automation; no token files."""

    def __init__(self, url: str):
        self.url = _origin(url)
        self._token: str | None = None
        self._expires_at = 0.0
        self._lock = Lock()

    def _credentials(self) -> dict[str, str] | None:
        client_id = os.environ.get("RUNAI_CLIENT_ID")
        secret = os.environ.get("RUNAI_CLIENT_SECRET")
        if client_id or secret:
            if not client_id or not secret:
                raise AuthenticationError(
                    "Set both RUNAI_CLIENT_ID and RUNAI_CLIENT_SECRET"
                )
            return {"clientId": client_id, "clientSecret": secret}
        entry = _read_private(_config_dir() / "runai-credentials.json").get(self.url)
        if entry is None:
            return None
        try:
            if not all(
                isinstance(entry[k], str) and entry[k]
                for k in ("client_id", "client_secret")
            ):
                raise ValueError
            return {
                "clientId": entry["client_id"],
                "clientSecret": entry["client_secret"],
            }
        except (ValueError, KeyError, TypeError):
            raise AuthenticationError("Invalid RunAI access-key credentials") from None

    def token(self, *, renew: bool = False) -> str:
        with self._lock:
            if not renew and self._token and time.monotonic() < self._expires_at:
                return self._token
            credentials = self._credentials()
            if credentials is None:
                raise AuthenticationError(
                    "RunAI access-key credentials are not configured"
                )
            response = _request_json(
                self.url + "/api/v1/token",
                body={
                    "grantType": "client_credentials",
                    **credentials,
                },
            )
            try:
                token = response["accessToken"]
                lifetime = float(response.get("expiresIn", 60))
                if (
                    not isinstance(token, str)
                    or not token
                    or not math.isfinite(lifetime)
                    or lifetime <= 0
                ):
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                raise AuthenticationError(
                    "Invalid RunAI access-token response"
                ) from None
            self._token = token
            self._expires_at = time.monotonic() + max(0, lifetime - 30)
            return token


class RunAIAuth(OAuthSession):
    """RunAI public-client browser PKCE, or explicitly configured access keys."""

    provider = "runai"

    def __init__(self, url: str):
        base = _origin(url)
        super().__init__(base, "runai-cli", base)
        self._access_key = AccessKeyAuth(base)

    def _discover(self) -> dict:
        if self._endpoints is None:
            deployment = _request_json(self.url + "/.well-known/openid-configuration")
            issuer = deployment["issuer"].rstrip("/")
            endpoints = _request_json(issuer + "/.well-known/openid-configuration")
            if endpoints.get("issuer", "").rstrip("/") != issuer:
                raise AuthenticationError("OIDC issuer mismatch")
            if "S256" not in endpoints.get("code_challenge_methods_supported", []):
                raise AuthenticationError("Issuer does not support S256 PKCE")
            self._endpoints = endpoints
        return self._endpoints

    def _login(self, *, remote: bool, port: int, timeout: int) -> dict:
        endpoints = self._discover()
        verifier, state = secrets.token_urlsafe(64), secrets.token_urlsafe(32)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .decode()
            .rstrip("=")
        )
        redirect = (
            self.url + "/oauth-code" if remote else f"http://localhost:{port}/callback"
        )
        url = (
            endpoints["authorization_endpoint"]
            + "?"
            + urlencode(
                {
                    "client_id": self._client_id,
                    "response_type": "code",
                    "scope": "openid",
                    "redirect_uri": redirect,
                    "state": state,
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                }
            )
        )
        code = _browser_code(url, state, remote=remote, port=port, timeout=timeout)
        return self._token_request(
            grant_type="authorization_code",
            code=code,
            redirect_uri=redirect,
            code_verifier=verifier,
        )

    def token(self, *, renew: bool = False) -> str:
        if self._access_key._credentials() is not None:
            return self._access_key.token(renew=renew)
        return super().token(renew=renew)


def get_auth(provider: str, url: str) -> OAuthSession:
    """Return a session without network access, prompting, or cache writes."""
    if provider == "runai":
        return RunAIAuth(url)
    if provider == "renku":
        return RenkuAuth(url)
    raise AuthenticationError(f"Unknown authentication provider: {provider}")
