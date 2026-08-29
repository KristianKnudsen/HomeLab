"""End-to-end tests for the encrypted-folder feature, driven through the
real HTTP routes with a stateful fake filebrowser backend (actually
stores bytes and honors Range, unlike conftest.py's FAKE_FS which only
covers directory listings) — this is what proves the whole pipeline
(auth -> lock gate -> encrypt-on-upload -> correct listed size ->
decrypt-on-download, including a Range request that straddles a chunk
boundary) works together, not just each piece in isolation.
"""
import io

import pytest
from fastapi import HTTPException

from api import storage
from api import encryption as enc


class _FakeResp:
    def __init__(self, status, json_body=None, read_body=b"", headers=None):
        self.status = status
        self._json_body = json_body
        self._read_body = read_body
        self.headers = headers or {}
        self.content = self

    async def json(self):
        return self._json_body

    async def read(self):
        return self._read_body

    async def iter_chunked(self, n):
        for i in range(0, len(self._read_body), n):
            yield self._read_body[i:i + n]

    def close(self):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakeFileBrowser:
    """Minimal in-memory stand-in: dirs is a set of directory paths,
    files maps path -> bytes. Enough of filebrowser's actual behavior
    (mkdir collisions 409, Range-aware download, recursive-looking
    listing) to exercise the real routes honestly."""

    def __init__(self):
        self.dirs = {"/"}
        self.files: dict[str, bytes] = {}

    async def call(self, method, path, params=None, data=None, headers=None, **kwargs):
        params = params or {}
        headers = headers or {}

        if method == "POST" and path == "/api/resources" and params.get("isDir") == "true":
            p = params["path"]
            if p in self.dirs or p in self.files:
                return _FakeResp(409)
            self.dirs.add(p)
            return _FakeResp(200)

        if method == "POST" and path == "/api/resources":
            p = params["path"]
            body = bytearray()
            async for chunk in data:
                body.extend(chunk)
            self.files[p] = bytes(body)
            return _FakeResp(200)

        if method == "GET" and path == "/api/resources":
            p = params["path"]
            if p in self.files:
                return _FakeResp(200, json_body={"type": "file", "size": len(self.files[p]), "name": p.rsplit("/", 1)[-1]})
            if p in self.dirs:
                prefix = p.rstrip("/") + "/"
                folders = [{"name": d[len(prefix):]} for d in self.dirs
                           if d != p and d.startswith(prefix) and "/" not in d[len(prefix):]]
                files = [{"name": f[len(prefix):], "size": len(c)} for f, c in self.files.items()
                         if f.startswith(prefix) and "/" not in f[len(prefix):]]
                return _FakeResp(200, json_body={"type": "directory", "folders": folders, "files": files})
            return _FakeResp(404)

        if method == "GET" and path == "/api/resources/download":
            p = params["file"]
            if p not in self.files:
                return _FakeResp(404)
            content = self.files[p]
            range_header = headers.get("Range")
            if range_header:
                a, b = range_header.removeprefix("bytes=").split("-", 1)
                start = int(a) if a else max(0, len(content) - int(b))
                end = min(int(b), len(content) - 1) if b else len(content) - 1
                sliced = content[start:end + 1]
                return _FakeResp(206, read_body=sliced, headers={
                    "Content-Length": str(len(sliced)),
                    "Content-Range": f"bytes {start}-{end}/{len(content)}",
                    "Content-Type": "application/octet-stream",
                })
            return _FakeResp(200, read_body=content, headers={
                "Content-Length": str(len(content)), "Content-Type": "application/octet-stream",
            })

        if method == "DELETE" and path == "/api/resources":
            p = params["path"]
            self.files.pop(p, None)
            self.dirs.discard(p)
            return _FakeResp(200)

        raise AssertionError(f"unhandled fake fb_call: {method} {path} {params}")


@pytest.fixture()
def fb(monkeypatch):
    fake = FakeFileBrowser()

    async def fake_call(method, path, **kwargs):
        return await fake.call(method, path, **kwargs)

    async def fake_mkdir(path, ignore_existing=False):
        resp = await fake.call("POST", "/api/resources", params={"path": path, "source": "storage", "isDir": "true"})
        if ignore_existing and resp.status == 409:
            return
        if resp.status not in (200, 201):
            raise HTTPException(resp.status, "filebrowser mkdir failed")

    monkeypatch.setattr(storage, "fb_call", fake_call)
    monkeypatch.setattr(storage, "fb_mkdir", fake_mkdir)
    return fake


def _login_fresh_session(client, username, password):
    """A brand-new session (distinct token_hash) for the same account —
    used to prove unlock state is per-session, not per-user."""
    r = client.post("/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200
    token = r.cookies["session"]
    client.cookies.clear()
    return {"Cookie": f"session={token}"}


def test_create_encrypted_folder(client, admin_cookies, fb):
    r = client.post("/storage/encrypted-folder", json={"path": "/enc-create-1", "passphrase": "correct horse battery"}, headers=admin_cookies)
    assert r.status_code == 200, r.text
    assert "/enc-create-1" in fb.dirs


def test_create_rejects_short_passphrase(client, admin_cookies, fb):
    r = client.post("/storage/encrypted-folder", json={"path": "/enc-short-pw", "passphrase": "short"}, headers=admin_cookies)
    assert r.status_code == 400


def test_create_rejects_existing_path(client, admin_cookies, fb):
    fb.dirs.add("/enc-collide")
    r = client.post("/storage/encrypted-folder", json={"path": "/enc-collide", "passphrase": "correct horse battery"}, headers=admin_cookies)
    assert r.status_code == 409


def test_create_rejects_nested_encrypted_zone(client, admin_cookies, fb):
    client.post("/storage/encrypted-folder", json={"path": "/enc-outer", "passphrase": "correct horse battery"}, headers=admin_cookies)
    r = client.post("/storage/encrypted-folder", json={"path": "/enc-outer/inner", "passphrase": "correct horse battery"}, headers=admin_cookies)
    assert r.status_code == 400


def test_folder_is_locked_for_a_different_session(client, admin_cookies, fb):
    client.post("/storage/encrypted-folder", json={"path": "/enc-locked-1", "passphrase": "correct horse battery"}, headers=admin_cookies)

    from tests.conftest import ADMIN_USERNAME, ADMIN_PASSWORD
    other_session = _login_fresh_session(client, ADMIN_USERNAME, ADMIN_PASSWORD)

    r = client.get("/storage/list", params={"path": "/enc-locked-1"}, headers=other_session)
    assert r.status_code == 403


def test_wrong_passphrase_is_rejected(client, admin_cookies, fb):
    client.post("/storage/encrypted-folder", json={"path": "/enc-wrongpw", "passphrase": "correct horse battery"}, headers=admin_cookies)

    from tests.conftest import ADMIN_USERNAME, ADMIN_PASSWORD
    other_session = _login_fresh_session(client, ADMIN_USERNAME, ADMIN_PASSWORD)

    r = client.post("/storage/unlock", json={"path": "/enc-wrongpw", "passphrase": "totally wrong guess"}, headers=other_session)
    assert r.status_code == 401


def test_correct_passphrase_unlocks(client, admin_cookies, fb):
    client.post("/storage/encrypted-folder", json={"path": "/enc-rightpw", "passphrase": "correct horse battery"}, headers=admin_cookies)

    from tests.conftest import ADMIN_USERNAME, ADMIN_PASSWORD
    other_session = _login_fresh_session(client, ADMIN_USERNAME, ADMIN_PASSWORD)

    assert client.get("/storage/list", params={"path": "/enc-rightpw"}, headers=other_session).status_code == 403
    r = client.post("/storage/unlock", json={"path": "/enc-rightpw", "passphrase": "correct horse battery"}, headers=other_session)
    assert r.status_code == 200
    assert client.get("/storage/list", params={"path": "/enc-rightpw"}, headers=other_session).status_code == 200


def test_parent_listing_marks_child_as_encrypted(client, admin_cookies, fb):
    client.post("/storage/encrypted-folder", json={"path": "/enc-marker", "passphrase": "correct horse battery"}, headers=admin_cookies)
    r = client.get("/storage/list", params={"path": "/"}, headers=admin_cookies)
    assert r.status_code == 200
    body = r.json()
    assert body["encrypted"] is False  # "/" itself isn't inside an encrypted zone
    item = next(i for i in body["items"] if i["path"] == "/enc-marker")
    assert item["encrypted"] is True


def test_listing_flags_itself_as_encrypted_when_inside_one(client, admin_cookies, fb):
    # Distinct from the child-marking test above — this is about the
    # folder BEING LISTED, which the frontend uses to gray out "New
    # Encrypted Folder" so it doesn't offer an action that always 400s.
    client.post("/storage/encrypted-folder", json={"path": "/enc-self-flag", "passphrase": "correct horse battery"}, headers=admin_cookies)
    r = client.get("/storage/list", params={"path": "/enc-self-flag"}, headers=admin_cookies)
    assert r.status_code == 200
    assert r.json()["encrypted"] is True


def test_unlock_lockout_after_repeated_wrong_passphrase(client, admin_cookies, fb):
    client.post("/storage/encrypted-folder", json={"path": "/enc-lockout", "passphrase": "correct horse battery"}, headers=admin_cookies)

    from tests.conftest import ADMIN_USERNAME, ADMIN_PASSWORD
    from api import security
    other_session = _login_fresh_session(client, ADMIN_USERNAME, ADMIN_PASSWORD)

    for _ in range(security.MAX_LOGIN_ATTEMPTS):
        r = client.post("/storage/unlock", json={"path": "/enc-lockout", "passphrase": "wrong"}, headers=other_session)
        assert r.status_code == 401

    r = client.post("/storage/unlock", json={"path": "/enc-lockout", "passphrase": "correct horse battery"}, headers=other_session)
    assert r.status_code == 429


def test_full_upload_list_download_round_trip(client, admin_cookies, fb):
    client.post("/storage/encrypted-folder", json={"path": "/enc-roundtrip", "passphrase": "correct horse battery"}, headers=admin_cookies)

    plaintext = bytes((i * 2654435761) % 256 for i in range(int(enc.CHUNK_PT * 2.5)))
    r = client.post(
        "/storage/upload", params={"path": "/enc-roundtrip"},
        files={"file": ("movie.bin", io.BytesIO(plaintext), "application/octet-stream")},
        headers=admin_cookies,
    )
    assert r.status_code == 200, r.text

    listing = client.get("/storage/list", params={"path": "/enc-roundtrip"}, headers=admin_cookies).json()
    item = listing["items"][0]
    assert item["name"] == "movie.bin"  # decrypted display name, not the opaque on-disk name
    assert item["size"] == len(plaintext)
    # The real on-disk path is opaque now — download has to use the path
    # the listing actually returned, not a guessed "<folder>/<realname>".
    file_path = item["path"]
    assert "movie.bin" not in file_path

    full = client.get("/storage/download", params={"path": file_path}, headers=admin_cookies)
    assert full.status_code == 200
    assert full.headers["content-disposition"].count("movie.bin") == 2  # ascii + UTF-8 filename* forms
    assert full.headers["content-type"] == "application/octet-stream"
    assert full.content == plaintext

    start, end = enc.CHUNK_PT - 10, enc.CHUNK_PT + 10
    ranged = client.get(
        "/storage/download", params={"path": file_path},
        headers={**admin_cookies, "Range": f"bytes={start}-{end}"},
    )
    assert ranged.status_code == 206
    assert ranged.headers["content-range"] == f"bytes {start}-{end}/{len(plaintext)}"
    assert ranged.content == plaintext[start:end + 1]


def test_delete_encrypted_folder_removes_db_row(client, admin_cookies, fb):
    client.post("/storage/encrypted-folder", json={"path": "/enc-delete-me", "passphrase": "correct horse battery"}, headers=admin_cookies)

    from api import db
    assert db.get_encrypted_folder("/enc-delete-me") is not None

    r = client.delete("/storage/item", params={"path": "/enc-delete-me"}, headers=admin_cookies)
    assert r.status_code == 200
    assert db.get_encrypted_folder("/enc-delete-me") is None


def test_on_disk_name_reveals_nothing_about_the_real_name(client, admin_cookies, fb):
    client.post("/storage/encrypted-folder", json={"path": "/enc-names-1", "passphrase": "correct horse battery"}, headers=admin_cookies)
    r = client.post(
        "/storage/upload", params={"path": "/enc-names-1"},
        files={"file": ("super secret plan.docx", io.BytesIO(b"hello"), "application/octet-stream")},
        headers=admin_cookies,
    )
    assert r.status_code == 200

    on_disk_names = list(fb.files.keys())
    assert len(on_disk_names) == 1
    assert "secret" not in on_disk_names[0].lower()
    assert "docx" not in on_disk_names[0].lower()

    listing = client.get("/storage/list", params={"path": "/enc-names-1"}, headers=admin_cookies).json()
    assert listing["items"][0]["name"] == "super secret plan.docx"


def test_subfolder_created_inside_encrypted_folder_also_gets_an_opaque_name(client, admin_cookies, fb):
    client.post("/storage/encrypted-folder", json={"path": "/enc-names-2", "passphrase": "correct horse battery"}, headers=admin_cookies)
    r = client.post("/storage/mkdir", params={"path": "/enc-names-2/My Documents"}, headers=admin_cookies)
    assert r.status_code == 200, r.text

    assert not any("My Documents" in d for d in fb.dirs)
    listing = client.get("/storage/list", params={"path": "/enc-names-2"}, headers=admin_cookies).json()
    assert listing["items"][0]["name"] == "My Documents"
    assert listing["items"][0]["type"] == "folder"


def test_reuploading_same_name_overwrites_instead_of_duplicating(client, admin_cookies, fb):
    client.post("/storage/encrypted-folder", json={"path": "/enc-names-3", "passphrase": "correct horse battery"}, headers=admin_cookies)
    for content in (b"version one", b"version two, longer content"):
        r = client.post(
            "/storage/upload", params={"path": "/enc-names-3"},
            files={"file": ("notes.txt", io.BytesIO(content), "text/plain")},
            headers=admin_cookies,
        )
        assert r.status_code == 200

    listing = client.get("/storage/list", params={"path": "/enc-names-3"}, headers=admin_cookies).json()
    assert len(listing["items"]) == 1  # not two — the second upload overwrote the first
    assert listing["items"][0]["size"] == len(b"version two, longer content")


def test_mkdir_rejects_a_duplicate_name_inside_encrypted_folder(client, admin_cookies, fb):
    client.post("/storage/encrypted-folder", json={"path": "/enc-names-4", "passphrase": "correct horse battery"}, headers=admin_cookies)
    assert client.post("/storage/mkdir", params={"path": "/enc-names-4/Photos"}, headers=admin_cookies).status_code == 200
    r = client.post("/storage/mkdir", params={"path": "/enc-names-4/Photos"}, headers=admin_cookies)
    assert r.status_code == 409


def test_new_encrypted_folder_rejected_when_already_inside_one_button_flag(client, admin_cookies, fb):
    # Covers the frontend's disabled-button flag, not just the 400 it
    # ultimately gets if bypassed.
    client.post("/storage/encrypted-folder", json={"path": "/enc-names-5", "passphrase": "correct horse battery"}, headers=admin_cookies)
    listing = client.get("/storage/list", params={"path": "/enc-names-5"}, headers=admin_cookies).json()
    assert listing["encrypted"] is True
