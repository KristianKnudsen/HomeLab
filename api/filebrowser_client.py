import os

import aiohttp
from fastapi import HTTPException

# ── FileBrowser Quantum client — https://github.com/gtsteffaniak/filebrowser ──
#
# The frontend never talks to filebrowser directly: it's on an internal-only
# docker network port, and everything goes through our own /storage/* routes
# (see api/main.py) using this ONE shared service account. Per-user isolation
# is enforced entirely in api/security.py's resolve_scope() — filebrowser
# itself has no idea our app has multiple users.
#
# Endpoint shapes below were confirmed against a live v1.5.3-stable instance
# (its public docs/wiki turned out to be wrong on several of these — e.g.
# login takes no JSON body, and download uses ?file= not ?path=):
#   POST   /api/auth/login?username=<u>      headers: X-Password, X-Secret
#            -> 200, body is the raw JWT (also set as a cookie)
#   GET    /api/resources?path=&source=      -> {name, files: [...], folders: [...]}
#            (folders/files omitted entirely when empty; items have no
#            "path" of their own — join parent path + name yourself)
#   POST   /api/resources?path=&source=&override=true   body: raw bytes
#   GET    /api/resources/download?file=&source=         -> raw bytes
#   DELETE /api/resources?path=&source=

FB_URL    = os.environ.get("FILEBROWSER_URL", "http://filebrowser:80")
FB_USER   = os.environ.get("FILEBROWSER_USER", "admin")
FB_PASS   = os.environ.get("FILEBROWSER_PASS", "admin")
FB_SOURCE = os.environ.get("FILEBROWSER_SOURCE", "storage")

_fb_session: aiohttp.ClientSession | None = None
_fb_token: str | None = None

def _fb_get_session() -> aiohttp.ClientSession:
    global _fb_session
    if _fb_session is None or _fb_session.closed:
        _fb_session = aiohttp.ClientSession()
    return _fb_session

async def _fb_login() -> str:
    global _fb_token
    session = _fb_get_session()
    async with session.post(
        f"{FB_URL}/api/auth/login",
        params={"username": FB_USER},
        headers={"X-Password": FB_PASS, "X-Secret": ""},
    ) as r:
        if r.status != 200:
            raise HTTPException(502, "could not authenticate to filebrowser")
        _fb_token = (await r.text()).strip()
    if not _fb_token:
        raise HTTPException(502, "filebrowser login succeeded but no token was returned")
    return _fb_token

async def fb_call(method: str, path: str, retry: bool = True, **kwargs) -> aiohttp.ClientResponse:
    """Calls the filebrowser API, logging in on first use and once more on 401.

    Returns the still-open ClientResponse on the shared session — callers
    consume/close it (`async with r:` or, for streaming, read to EOF).
    """
    global _fb_token
    if _fb_token is None:
        await _fb_login()

    session = _fb_get_session()
    # Copy, don't pop — kwargs is reused below on a 401 retry, so the
    # caller's own headers (e.g. Range) need to still be there afterward.
    request_headers = dict(kwargs.pop("headers", None) or {})
    request_headers["Authorization"] = f"Bearer {_fb_token}"
    r = await session.request(method, f"{FB_URL}{path}", headers=request_headers, **kwargs)

    if r.status == 401 and retry:
        r.close()
        _fb_token = None
        del request_headers["Authorization"]
        return await fb_call(method, path, retry=False, headers=request_headers, **kwargs)

    return r

def fb_child_path(parent: str, name: str) -> str:
    return (parent.rstrip("/") + "/" + name).replace("//", "/")

async def fb_mkdir(path: str, ignore_existing: bool = False):
    """Used both by the public /storage/mkdir route and internally to
    provision a new member's root folder at account-creation time.

    ignore_existing=True treats a 409 (folder already there) as success —
    used when provisioning a new user's folder, since a pre-existing
    folder there is a legitimate way to pre-load files for them before
    their account exists, not a failure.
    """
    r = await fb_call("POST", "/api/resources", params={"path": path, "source": FB_SOURCE, "isDir": "true"})
    async with r:
        if ignore_existing and r.status == 409:
            return
        if r.status not in (200, 201):
            raise HTTPException(r.status, "filebrowser mkdir failed")
