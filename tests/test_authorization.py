"""Every route that should require login, or require admin, actually does —
both logged out and logged in as a plain member. This is the boundary the
whole app's security rests on, so it's tested directly at the HTTP layer
rather than trusted to hold because the code "looks right".
"""
import pytest

# (method, path, kwargs) for every endpoint that must reject an
# unauthenticated caller. kwargs supplies whatever body/params/files are
# needed to make it past request validation, so a 401 can't be masked by an
# unrelated 422.
PROTECTED_ENDPOINTS = [
    ("get",    "/clients/list",                    {}),
    ("get",    "/storage/list",                    {"params": {"path": "/"}}),
    ("get",    "/storage/download",                {"params": {"path": "/x"}}),
    ("post",   "/storage/upload",                  {"params": {"path": "/"}, "files": {"file": ("t.txt", b"hi", "text/plain")}}),
    ("post",   "/storage/mkdir",                   {"params": {"path": "/newdir"}}),
    ("delete", "/storage/item",                    {"params": {"path": "/x"}}),
    ("get",    "/admin/users",                     {}),
    ("post",   "/admin/users",                     {"json": {"username": "eve", "password": "eve-password-1", "role": "member"}}),
    ("post",   "/admin/users/1/reset-password",    {"json": {"password": "new-password-1"}}),
    ("delete", "/admin/users/1",                   {}),
]

# The admin-only subset of the above — these must also reject a logged-in
# member, not just an anonymous caller.
ADMIN_ONLY_ENDPOINTS = [
    ("get",    "/clients/list",                    {}),
    ("get",    "/admin/users",                     {}),
    ("post",   "/admin/users",                     {"json": {"username": "eve2", "password": "eve-password-1", "role": "member"}}),
    ("post",   "/admin/users/1/reset-password",    {"json": {"password": "new-password-1"}}),
    ("delete", "/admin/users/1",                   {}),
]


@pytest.mark.parametrize("method,path,kwargs", PROTECTED_ENDPOINTS)
def test_requires_login(client, method, path, kwargs):
    r = getattr(client, method)(path, **kwargs)
    assert r.status_code == 401, f"{method.upper()} {path} returned {r.status_code}, expected 401: {r.text}"


@pytest.mark.parametrize("method,path,kwargs", ADMIN_ONLY_ENDPOINTS)
def test_requires_admin_not_just_login(client, alice_cookies, method, path, kwargs):
    r = getattr(client, method)(path, headers=alice_cookies, **kwargs)
    assert r.status_code == 403, f"{method.upper()} {path} as a member returned {r.status_code}, expected 403: {r.text}"


def test_member_can_reach_their_own_storage(client, alice_cookies, mocked_filebrowser):
    r = client.get("/storage/list", params={"path": "/"}, headers=alice_cookies)
    assert r.status_code == 200


def test_auth_me_reports_unauthenticated_without_error(client):
    # Not a 401 by design — the page shell fetches this to decide whether
    # to show the login screen, so it must succeed either way.
    r = client.get("/auth/me")
    assert r.status_code == 200
    assert r.json() == {"authenticated": False}


def test_auth_me_reports_role_when_logged_in(client, alice_cookies):
    r = client.get("/auth/me", headers=alice_cookies)
    assert r.status_code == 200
    body = r.json()
    assert body["authenticated"] is True
    assert body["role"] == "member"


def test_logout_invalidates_the_session(client):
    from tests.conftest import cookie_header

    login = client.post("/auth/login", json={"username": "bob", "password": "bob-password-1"})
    headers = cookie_header(login.cookies["session"])
    client.cookies.clear()  # this login's own Set-Cookie shouldn't linger in the shared jar
    assert client.get("/auth/me", headers=headers).json()["authenticated"] is True

    logout = client.post("/auth/logout", headers=headers)
    assert logout.status_code == 200

    assert client.get("/auth/me", headers=headers).json()["authenticated"] is False
    # The now-dead session shouldn't work on a real protected route either,
    # not just the informational /auth/me.
    assert client.get("/storage/list", params={"path": "/"}, headers=headers).status_code == 401


def test_garbage_session_cookie_is_rejected(client):
    r = client.get("/storage/list", params={"path": "/"}, headers={"Cookie": "session=not-a-real-token"})
    assert r.status_code == 401
