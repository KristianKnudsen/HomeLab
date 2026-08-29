"""api/security.py's resolve_scope() is the entire isolation boundary
between member accounts (see its own module comment) — a member's client
path is always resolved underneath their own /users/<username> folder,
admin's is unrestricted. These tests try to break out of that boundary
directly, the way a malicious path parameter would.
"""
import pytest
from fastapi import HTTPException

from api.security import User, resolve_scope, to_virtual

ALICE = User(id=1, username="alice", role="member")
ADMIN = User(id=2, username="root", role="admin")


@pytest.mark.parametrize("client_path", [
    "/",
    "/photos",
    "/photos/../photos",   # normalizes harmlessly within their own tree
])
def test_member_stays_confined_for_ordinary_paths(client_path):
    real = resolve_scope(ALICE, client_path)
    assert real == "/users/alice" or real.startswith("/users/alice/")


@pytest.mark.parametrize("client_path", [
    "/../bob",
    "/../../users/bob",
    "/../../../etc/passwd",
    "/..",
    "/../../../../../../../../etc/passwd",
])
def test_member_cannot_traverse_out_of_their_folder(client_path):
    real = resolve_scope(ALICE, client_path)
    # The only property that actually matters: whatever it resolves to,
    # it's confined under alice's own real folder. (A leading "../.." gets
    # clamped to "/" by normpath before it's ever prefixed with alice's
    # root, so at worst this lands on a harmless, likely-nonexistent
    # subfolder *inside* her own tree — e.g. "/users/alice/etc/passwd" —
    # never an escape to the real /etc or another member's folder, even
    # though a naive substring check would flag that path as suspicious.)
    assert real == "/users/alice" or real.startswith("/users/alice/")
    assert real != "/users/bob" and not real.startswith("/users/bob/")
    assert real != "/etc" and not real.startswith("/etc/")


def test_member_cannot_reach_another_members_real_folder():
    real = resolve_scope(ALICE, "/../bob/secret.txt")
    assert real != "/users/bob/secret.txt"
    assert real.startswith("/users/alice/")


def test_admin_is_unrestricted():
    assert resolve_scope(ADMIN, "/users/bob") == "/users/bob"
    assert resolve_scope(ADMIN, "/../../etc/passwd") == "/etc/passwd"


def test_rejects_backslashes_and_null_bytes():
    with pytest.raises(HTTPException) as exc:
        resolve_scope(ALICE, "/foo\\..\\..\\bar")
    assert exc.value.status_code == 400

    with pytest.raises(HTTPException):
        resolve_scope(ALICE, "/foo\0bar")


def test_to_virtual_never_exposes_the_real_users_root_to_a_member():
    # A member's own root always presents as "/", regardless of the real
    # underlying path — never "/users/alice", which would leak the shared
    # layout other accounts live under.
    assert to_virtual(ALICE, "/users/alice") == "/"
    assert to_virtual(ALICE, "/users/alice/photos") == "/photos"
    # A real path outside their own folder (shouldn't happen given
    # resolve_scope, but if it ever did) must not leak as a valid-looking
    # virtual path either.
    assert to_virtual(ALICE, "/users/bob/secret.txt") == "/"


def test_to_virtual_is_identity_for_admin():
    assert to_virtual(ADMIN, "/users/bob/secret.txt") == "/users/bob/secret.txt"
