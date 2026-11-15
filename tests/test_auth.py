import base64
import hashlib
import json
import os
import threading
import time
from urllib.parse import parse_qs, urlsplit

import pytest
from click.testing import CliRunner

from hiraku import auth
from hiraku.cli import main
from hiraku.errors import AuthenticationError

URL = "https://runai.example"
ISSUER = "https://identity.example/realm"


@pytest.fixture(autouse=True)
def isolated_credentials(monkeypatch, tmp_path):
    for name in (
        "RUNAI_CLIENT_ID",
        "RUNAI_CLIENT_SECRET",
        "RENKU_CLIENT_ID",
        "RENKU_OIDC_ISSUER",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))


def store(session, *, expiry=None, refresh="refresh", token="token"):
    session._save(
        {
            "access_token": token,
            "refresh_token": refresh,
            "expires_at": time.time() + 300 if expiry is None else expiry,
        }
    )


def oidc():
    return {
        "issuer": ISSUER,
        "authorization_endpoint": ISSUER + "/auth",
        "token_endpoint": ISSUER + "/token",
        "code_challenge_methods_supported": ["S256"],
    }


@pytest.mark.parametrize("provider", ["renku", "runai"])
def test_executors_can_require_login_without_prompting(provider, monkeypatch):
    monkeypatch.setattr(
        auth, "_request_json", lambda *a, **k: pytest.fail("No network")
    )
    monkeypatch.setattr(auth, "_browser_code", lambda *a, **k: pytest.fail("No prompt"))
    session = auth.get_auth(provider, URL)
    with pytest.raises(AuthenticationError, match=f"hiraku auth login {provider}"):
        session.token()
    assert session.status()["state"] == "logged_out"


def test_runai_browser_pkce_login_and_reuse_across_processes(monkeypatch, capsys):
    requests = []
    verifier = {}

    def request(url, **kwargs):
        requests.append((url, kwargs))
        if len(requests) == 1:
            return {"issuer": ISSUER, "token_endpoint": URL + "/api/v2/token"}
        if len(requests) == 2:
            return oidc()
        assert url == ISSUER + "/token"
        fields = kwargs["body"]
        assert fields["grant_type"] == "authorization_code"
        assert fields["client_id"] == "runai-cli"
        assert fields["code"] == "browser-code"
        assert "client_secret" not in fields
        challenge = (
            base64.urlsafe_b64encode(
                hashlib.sha256(fields["code_verifier"].encode()).digest()
            )
            .decode()
            .rstrip("=")
        )
        assert verifier["challenge"] == challenge
        return {
            "access_token": "private-access",
            "refresh_token": "private-refresh",
            "expires_in": 300,
        }

    def browser(url, state, **kwargs):
        query = parse_qs(urlsplit(url).query)
        assert query["state"] == [state]
        assert query["redirect_uri"] == [URL + "/oauth-code"]
        assert query["code_challenge_method"] == ["S256"]
        verifier["challenge"] = query["code_challenge"][0]
        assert kwargs["remote"]
        return "browser-code"

    monkeypatch.setattr(auth, "_request_json", request)
    monkeypatch.setattr(auth, "_browser_code", browser)
    auth.get_auth("runai", URL).login(remote=True)
    monkeypatch.setattr(
        auth, "_request_json", lambda *a, **k: pytest.fail("Cache only")
    )
    session = auth.get_auth("runai", URL)
    assert session.token() == "private-access"
    assert session.status()["state"] == "valid"
    output = capsys.readouterr()
    assert "private-access" not in output.out + output.err
    assert "private-refresh" not in output.out + output.err
    if os.name == "posix":
        assert session._cache_path().stat().st_mode & 0o077 == 0


def test_renku_device_login_and_existing_cache_layout(monkeypatch):
    responses = iter(
        [
            {
                "token_endpoint": "https://id/token",
                "device_authorization_endpoint": "https://id/device",
            },
            {
                "device_code": "dc",
                "user_code": "AB-CD",
                "verification_uri": "https://id/verify",
                "interval": 1,
            },
            {"error": "authorization_pending"},
            {"error": "slow_down"},
            {"access_token": "tok", "refresh_token": "r", "expires_in": 300},
        ]
    )
    delays = []
    monkeypatch.setattr(auth, "_request_json", lambda *a, **k: next(responses))
    monkeypatch.setattr(auth.time, "sleep", delays.append)
    session = auth.get_auth("renku", "https://renkulab.example")
    session.login()
    assert delays == [1, 1, 6]
    cache = json.loads(session._cache_path().read_text())
    assert (
        cache["https://renkulab.example/auth/realms/Renku"]["renku-cli"]["access_token"]
        == "tok"
    )
    assert auth.get_auth("renku", "https://renkulab.example").token() == "tok"


@pytest.mark.parametrize("replacement", [None, "rotated-refresh"])
def test_refresh_preserves_or_rotates_cached_token(monkeypatch, replacement):
    session = auth.get_auth("runai", URL)
    store(session, expiry=0, refresh="original-refresh")

    def request(**fields):
        assert fields == {
            "grant_type": "refresh_token",
            "refresh_token": "original-refresh",
        }
        return {
            "access_token": "renewed",
            "expires_in": 300,
            **({"refresh_token": replacement} if replacement else {}),
        }

    monkeypatch.setattr(session, "_token_request", request)
    assert session.token() == "renewed"
    assert session._load()["refresh_token"] == (replacement or "original-refresh")


def test_rejected_refresh_requires_login_and_removes_revoked_session(monkeypatch):
    session = auth.get_auth("runai", URL)
    store(session, expiry=0)
    monkeypatch.setattr(
        session, "_token_request", lambda **k: {"error": "invalid_grant"}
    )
    with pytest.raises(AuthenticationError, match="Login required"):
        session.token()
    assert session.status()["state"] == "logged_out"


def test_refresh_network_failure_preserves_session(monkeypatch):
    session = auth.get_auth("runai", URL)
    store(session, expiry=0)
    before = session._cache_path().read_bytes()

    def unavailable(**kwargs):
        raise AuthenticationError("network outage")

    monkeypatch.setattr(session, "_token_request", unavailable)
    with pytest.raises(AuthenticationError, match="network outage"):
        session.token()
    assert session._cache_path().read_bytes() == before


@pytest.mark.parametrize("provider", ["renku", "runai"])
def test_sessions_are_scoped_and_logout_preserves_other_deployments(provider):
    first = auth.get_auth(provider, URL)
    second = auth.get_auth(provider, "https://other.example")
    store(first)
    store(second, token="other")
    first.logout()
    assert first.status()["state"] == "logged_out"
    assert second.token() == "other"
    with pytest.raises(AuthenticationError, match="Login required"):
        auth.get_auth(provider, URL).token()


def test_renku_client_and_issuer_scope():
    first = auth.RenkuAuth(URL, issuer="https://id/realm", client_id="a")
    other_client = auth.RenkuAuth(URL, issuer="https://id/realm", client_id="b")
    other_issuer = auth.RenkuAuth(URL, issuer="https://other/realm", client_id="a")
    store(first)
    for session in (other_client, other_issuer):
        assert session.status()["state"] == "logged_out"


def test_refresh_after_401_is_serialized(monkeypatch):
    session = auth.get_auth("runai", URL)
    store(session)
    assert session.token() == "token"
    # A second process already renewed the rejected token.
    store(session, token="new-token")
    monkeypatch.setattr(
        session, "_token_request", lambda **k: pytest.fail("Already renewed")
    )
    assert session.token(renew=True) == "new-token"


def test_waits_for_other_process_and_reuses_its_token():
    session = auth.get_auth("renku", URL)
    path = session._cache_path()
    path.parent.mkdir(parents=True)
    held = threading.Event()

    def other_process():
        with session._lock(1):
            held.set()
            time.sleep(0.15)
            store(session)

    worker = threading.Thread(target=other_process)
    worker.start()
    assert held.wait(2)
    try:
        assert session.token() == "token"
    finally:
        worker.join()


def test_poller_does_not_wait_for_login_in_progress(monkeypatch):
    monkeypatch.setattr(auth, "POLL_LOCK_TIMEOUT", 0.02)
    session = auth.get_auth("renku", URL)
    with (
        session._lock(1),
        pytest.raises(AuthenticationError, match="Another Hiraku process"),
    ):
        session.token()


def test_fresh_cache_does_not_wait_for_login_lock():
    session = auth.get_auth("renku", URL)
    store(session)
    with session._lock(1):
        assert session.token() == "token"


def test_atomic_cache_replace_retries(monkeypatch):
    session = auth.get_auth("renku", URL)
    replace = os.replace
    attempts = []

    def flaky(source, target):
        attempts.append(1)
        if len(attempts) <= 2:
            raise PermissionError
        replace(source, target)

    monkeypatch.setattr(auth.os, "replace", flaky)
    monkeypatch.setattr(auth.time, "sleep", lambda s: None)
    store(session)
    assert len(attempts) == 3 and session.token() == "token"


def test_failed_cache_replace_cleans_temporary_file(monkeypatch):
    session = auth.get_auth("renku", URL)

    def denied(*args):
        raise PermissionError

    monkeypatch.setattr(auth.os, "replace", denied)
    monkeypatch.setattr(auth.time, "sleep", lambda s: None)
    with pytest.raises(PermissionError):
        store(session)
    assert not list(session._cache_path().parent.glob("*.tmp"))


def test_access_keys_remain_available_and_renew(monkeypatch):
    monkeypatch.setenv("RUNAI_CLIENT_ID", "client")
    monkeypatch.setenv("RUNAI_CLIENT_SECRET", "secret")
    requests = []

    def request(url, **kwargs):
        requests.append((url, kwargs))
        return {"accessToken": f"token-{len(requests)}", "expiresIn": 300}

    monkeypatch.setattr(auth, "_request_json", request)
    session = auth.get_auth("runai", URL)
    assert session.token() == session.token() == "token-1"
    assert session.token(renew=True) == "token-2"
    assert requests[0][1]["body"] == {
        "grantType": "client_credentials",
        "clientId": "client",
        "clientSecret": "secret",
    }


def test_access_key_file_is_deployment_scoped_and_private(tmp_path):
    path = tmp_path / "hiraku" / "runai-credentials.json"
    path.parent.mkdir()
    path.write_text(
        json.dumps({URL: {"client_id": "client", "client_secret": "secret"}})
    )
    path.chmod(0o600)
    assert auth.AccessKeyAuth(URL)._credentials()["clientId"] == "client"
    assert auth.AccessKeyAuth("https://other.example")._credentials() is None
    if os.name == "posix":
        path.chmod(0o644)
        with pytest.raises(AuthenticationError, match="private"):
            auth.AccessKeyAuth(URL)._credentials()


def test_partial_environment_does_not_mix_credentials(monkeypatch):
    monkeypatch.setenv("RUNAI_CLIENT_ID", "client")
    with pytest.raises(AuthenticationError, match="both"):
        auth.get_auth("runai", URL).token()


@pytest.mark.parametrize(
    "supplied",
    [
        "https://runai.example/oauth-code?code=abc&state=wrong",
        "",
        "not a code",
    ],
)
def test_remote_code_rejects_bad_input(monkeypatch, supplied):
    monkeypatch.setattr(auth.getpass, "getpass", lambda *a: supplied)
    with pytest.raises(AuthenticationError):
        auth._browser_code(
            "https://id/auth", "state", remote=True, port=43121, timeout=10
        )


def test_local_browser_callback_validates_state_without_logging_code(
    monkeypatch, capsys
):
    import socket
    import urllib.error
    import urllib.request

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    results = []
    workers = []

    def open_browser(url):
        def callback():
            base = f"http://127.0.0.1:{port}/callback?"
            try:
                urllib.request.urlopen(base + "state=wrong&code=bad", timeout=5)
            except urllib.error.HTTPError as exc:
                results.append(exc.code)
            with urllib.request.urlopen(
                base + "state=correct&code=private-code", timeout=5
            ) as r:
                results.append(r.status)

        worker = threading.Thread(target=callback)
        workers.append(worker)
        worker.start()

    monkeypatch.setattr(auth.webbrowser, "open", open_browser)
    assert (
        auth._browser_code(
            "https://id/auth", "correct", remote=False, port=port, timeout=5
        )
        == "private-code"
    )
    for worker in workers:
        worker.join()
    assert results == [400, 200]
    output = capsys.readouterr()
    assert "private-code" not in output.out + output.err


def test_auth_commands_work_outside_project_and_never_print_tokens(
    monkeypatch, tmp_path
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        auth.RunAIAuth,
        "_login",
        lambda *a, **k: {
            "access_token": "private-access",
            "refresh_token": "private-refresh",
            "expires_in": 300,
        },
    )
    runner = CliRunner()
    login = runner.invoke(main, ["auth", "login", "runai", "--url", URL, "--remote"])
    assert login.exit_code == 0, login.output
    status = runner.invoke(main, ["auth", "status", "runai", "--url", URL])
    assert status.exit_code == 0, status.output
    assert json.loads(status.output)["state"] == "valid"
    assert "private-access" not in login.output + status.output
    assert "private-refresh" not in login.output + status.output
    logout = runner.invoke(main, ["auth", "logout", "runai", "--url", URL])
    assert logout.exit_code == 0, logout.output
    assert auth.get_auth("runai", URL).status()["state"] == "logged_out"


def test_discovery_rejects_issuer_mismatch(monkeypatch):
    responses = iter([{"issuer": ISSUER}, {**oidc(), "issuer": "https://other"}])
    monkeypatch.setattr(auth, "_request_json", lambda *a, **k: next(responses))
    with pytest.raises(AuthenticationError, match="issuer mismatch"):
        auth.get_auth("runai", URL).login(remote=True)


@pytest.mark.parametrize("provider", ["runai", "renku"])
def test_fresh_instance_observes_logout(provider):
    session = auth.get_auth(provider, URL)
    store(session)
    assert session.token() == "token"
    auth.get_auth(provider, URL).logout()
    with pytest.raises(AuthenticationError, match="Login required"):
        session.token()


def test_browser_timeout_preserves_cached_session(monkeypatch):
    session = auth.get_auth("runai", URL)
    store(session)
    before = session._cache_path().read_bytes()
    monkeypatch.setattr(session, "_discover", oidc)

    def canceled(*args, **kwargs):
        raise AuthenticationError("Login timed out")

    monkeypatch.setattr(auth, "_browser_code", canceled)
    with pytest.raises(AuthenticationError, match="timed out"):
        session.login()
    assert session._cache_path().read_bytes() == before


@pytest.mark.parametrize("provider", ["runai", "renku"])
def test_auth_http_error_does_not_expose_tokens(monkeypatch, provider):
    import io
    from urllib.error import HTTPError

    def rejected(*args, **kwargs):
        raise HTTPError(
            "https://id/token",
            403,
            "Forbidden",
            {},
            io.BytesIO(b'{"access_token":"private-value"}'),
        )

    monkeypatch.setattr(auth._opener, "open", rejected)
    session = auth.get_auth(provider, URL)
    with pytest.raises(AuthenticationError, match="HTTP 403") as caught:
        session.login()
    assert "private-value" not in str(caught.value)
