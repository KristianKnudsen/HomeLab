import os
import tempfile

# Must run before any api.* module is imported below — api/db.py reads
# DATA_DIR and api/main.py reads ROUTER_*/ADMIN_* at import time, so the
# real .env values (and the real, non-test database) would otherwise win.
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="asuswrt_test_")
os.environ.setdefault("ROUTER_HOST", "test-router.invalid")
os.environ.setdefault("ROUTER_USER", "test")
os.environ.setdefault("ROUTER_PASS", "test")
os.environ.setdefault("ADMIN_USERNAME", "admin")
os.environ.setdefault("ADMIN_PASSWORD", "admin-test-password-1")
os.environ.setdefault("COOKIE_SECURE", "false")
os.environ.setdefault("FILEBROWSER_URL", "http://filebrowser.invalid")
os.environ.setdefault("FILEBROWSER_USER", "admin")
os.environ.setdefault("FILEBROWSER_PASS", "admin")
os.environ.setdefault("FILEBROWSER_SOURCE", "storage")

import pytest
from fastapi.testclient import TestClient

import api.main as main
from api import db
from api import storage
from api.security import hash_password

ADMIN_USERNAME = os.environ["ADMIN_USERNAME"]
ADMIN_PASSWORD = os.environ["ADMIN_PASSWORD"]
ALICE_PASSWORD = "alice-password-1"
BOB_PASSWORD = "bob-password-1"


async def _noop_fb_mkdir(*args, **kwargs):
    return None


# The real target (filebrowser) isn't running in tests, and none of what's
# being tested here — auth, role checks, per-user path scoping — needs it.
# Patched onto api.main (not api.filebrowser_client) because main.py did
# `from .filebrowser_client import fb_mkdir`, binding its own name to it.
main.fb_mkdir = _noop_fb_mkdir


@pytest.fixture(scope="session")
def anyio_backend():
    # anyio's pytest plugin (pulled in transitively by FastAPI's
    # TestClient) defaults to running async tests under both asyncio and
    # trio — trio isn't installed, so pin to asyncio only.
    return "asyncio"


@pytest.fixture(scope="session")
def client():
    with TestClient(main.app) as c:
        yield c


@pytest.fixture(autouse=True)
def _clean_cookie_jar(client):
    # httpx.Client absorbs every response's Set-Cookie into a persistent
    # jar — including from calls that only meant to pass a cookie for
    # *that* request via cookies=/headers= — and this client is shared
    # (session-scoped) across the whole test file. Without resetting it
    # between tests, one test logging in would silently leak into the
    # next test's "should be logged out" assertions.
    client.cookies.clear()
    yield
    client.cookies.clear()


@pytest.fixture(scope="session", autouse=True)
def _seed_users(client):
    # client fixture already triggered app startup, which creates the
    # admin account and the users table — safe to insert more here.
    db.create_user("alice", hash_password(ALICE_PASSWORD), "member")
    db.create_user("bob", hash_password(BOB_PASSWORD), "member")


def _login_token(client, username, password):
    r = client.post("/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    token = r.cookies["session"]
    client.cookies.clear()  # don't let this login itself join the shared jar
    return token


def cookie_header(token: str) -> dict:
    # Sent as a raw header rather than httpx's cookies= so it never gets
    # absorbed into the shared client's persistent jar (see
    # _clean_cookie_jar above) — this stays strictly per-request.
    return {"Cookie": f"session={token}"}


@pytest.fixture(scope="session")
def admin_cookies(client, _seed_users):
    return cookie_header(_login_token(client, ADMIN_USERNAME, ADMIN_PASSWORD))


@pytest.fixture(scope="session")
def alice_cookies(client, _seed_users):
    return cookie_header(_login_token(client, "alice", ALICE_PASSWORD))


@pytest.fixture(scope="session")
def bob_cookies(client, _seed_users):
    return cookie_header(_login_token(client, "bob", BOB_PASSWORD))


# ── Fake filebrowser backend ─────────────────────────────────────────
# filebrowser isn't running in tests. This stands in for it wherever a
# test needs a real 200-level response (not just proving the auth
# boundary rejects a request before ever reaching it).

class _FakeFbResponse:
    def __init__(self, status, body=None):
        self.status = status
        self._body = body or {}

    async def json(self):
        return self._body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


# Real (filebrowser-side) paths only — resolve_scope() is what's responsible
# for ever turning a member's request into one of these.
FAKE_FS = {
    "/": {"folders": [{"name": "users"}], "files": []},
    "/users": {"folders": [{"name": "alice"}, {"name": "bob"}], "files": []},
    "/users/alice": {"folders": [], "files": [{"name": "alice-secret.txt", "size": 10, "modified": None}]},
    "/users/bob": {"folders": [], "files": [{"name": "bob-secret.txt", "size": 10, "modified": None}]},
}


async def _fake_fb_call(method, path, params=None, **kwargs):
    real_path = (params or {}).get("path", "/")
    if real_path in FAKE_FS:
        return _FakeFbResponse(200, FAKE_FS[real_path])
    return _FakeFbResponse(404, {})


@pytest.fixture()
def mocked_filebrowser(monkeypatch):
    # api/storage.py did `from .filebrowser_client import fb_call`, so
    # storage.fb_call is what the route actually calls — patching
    # filebrowser_client.fb_call wouldn't reach it.
    monkeypatch.setattr(storage, "fb_call", _fake_fb_call)
