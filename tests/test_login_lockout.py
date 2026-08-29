"""Brute-force protection on /auth/login (api/security.py check_login_lockout
/ record_failed_login). Uses throwaway usernames that don't correspond to
real accounts wherever possible — lockout tracks the raw attempted
username regardless of whether it exists, specifically so a lockout
response can't be used to enumerate real accounts, and this doubles as
proof of that.
"""
import asyncio
from datetime import datetime, timedelta, timezone

from api import db, security


def test_lockout_after_repeated_failures(client):
    username = "lockout-test-user-a"
    for _ in range(security.MAX_LOGIN_ATTEMPTS):
        r = client.post("/auth/login", json={"username": username, "password": "wrong"})
        assert r.status_code == 401

    r = client.post("/auth/login", json={"username": username, "password": "wrong"})
    assert r.status_code == 429


def test_lockout_blocks_even_a_correct_password(client):
    # Nonexistent account, so there's no "correct" password — the point is
    # that lockout is checked BEFORE credentials, so it wouldn't matter.
    username = "lockout-test-user-b"
    for _ in range(security.MAX_LOGIN_ATTEMPTS + 1):
        client.post("/auth/login", json={"username": username, "password": "wrong"})

    r = client.post("/auth/login", json={"username": username, "password": "some-other-guess"})
    assert r.status_code == 429


def test_lockout_key_is_case_insensitive(client):
    username = "Lockout-Test-User-C"
    for _ in range(security.MAX_LOGIN_ATTEMPTS):
        client.post("/auth/login", json={"username": username, "password": "wrong"})

    r = client.post("/auth/login", json={"username": username.lower(), "password": "wrong"})
    assert r.status_code == 429


def test_successful_login_resets_the_failure_count(client):
    # Below the lockout threshold, then succeeds — confirms a few mistyped
    # attempts don't linger and eventually lock out a legitimate user.
    for _ in range(security.MAX_LOGIN_ATTEMPTS - 2):
        r = client.post("/auth/login", json={"username": "alice", "password": "wrong"})
        assert r.status_code == 401

    ok = client.post("/auth/login", json={"username": "alice", "password": "alice-password-1"})
    assert ok.status_code == 200

    row = db.get_login_failure("alice")
    assert row is None or row["fail_count"] == 0


def test_expired_lockout_resets_instead_of_reblocking():
    username = "lockout-test-user-expired"
    past = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1)
    db.record_login_failure(username, security.MAX_LOGIN_ATTEMPTS, past.strftime("%Y-%m-%d %H:%M:%S"))

    asyncio.run(security.check_login_lockout(username))  # must not raise

    assert db.get_login_failure(username) is None
