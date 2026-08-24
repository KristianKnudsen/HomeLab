import os
from pathlib import Path
from urllib.parse import quote
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query, UploadFile, File
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from asusrouter import AsusRouter, AsusData
from asusrouter.modules.client import ConnectionState
import aiohttp

load_dotenv()

ROOT     = Path(__file__).parent.parent
FRONTEND = ROOT / "frontend"
ASSETS   = ROOT / "assets"

app = FastAPI()
app.mount("/ui", StaticFiles(directory=FRONTEND), name="frontend")

router = AsusRouter(
    hostname=os.environ["ROUTER_HOST"],
    username=os.environ["ROUTER_USER"],
    password=os.environ["ROUTER_PASS"],
    use_ssl=False,
)

@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return FileResponse(ASSETS / "dharma_wheel_32x32.png", media_type="image/png")

@app.get("/favicon.svg", include_in_schema=False)
async def favicon_svg():
    return FileResponse(ASSETS / "dharma_wheel_thick_rim.svg", media_type="image/svg+xml")

@app.get("/")
def home():
    return FileResponse(FRONTEND / "index.html")

@app.get("/clients")
async def get_clients():
    await router.async_connect()
    clients = await router.async_get_data(AsusData.CLIENTS)
    connected = {
        mac: {
            "name": client.description.name,
            "ip": client.connection.ip_address,
            "type": client.connection.type.value,
        }
        for mac, client in clients.items()
        if client.state == ConnectionState.CONNECTED
    }
    return connected

# ── Storage (proxies FileBrowser Quantum — https://github.com/gtsteffaniak/filebrowser) ──
#
# The frontend never talks to filebrowser directly: it's on an internal-only
# docker network port, and everything goes through the routes below (same
# pattern as /clients proxying the router). This also means only this file
# needs updating if filebrowser's API changes shape.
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

async def _fb_call(method: str, path: str, retry: bool = True, **kwargs) -> aiohttp.ClientResponse:
    """Calls the filebrowser API, logging in on first use and once more on 401.

    Returns the still-open ClientResponse on the shared session — callers
    consume/close it (`async with r:` or, for streaming, read to EOF).
    """
    global _fb_token
    if _fb_token is None:
        await _fb_login()

    session = _fb_get_session()
    headers = kwargs.pop("headers", {})
    headers["Authorization"] = f"Bearer {_fb_token}"
    r = await session.request(method, f"{FB_URL}{path}", headers=headers, **kwargs)

    if r.status == 401 and retry:
        r.close()
        _fb_token = None
        return await _fb_call(method, path, retry=False, **kwargs)

    return r

def _fb_child_path(parent: str, name: str) -> str:
    return (parent.rstrip("/") + "/" + name).replace("//", "/")

@app.get("/storage/list")
async def storage_list(path: str = "/"):
    r = await _fb_call("GET", "/api/resources", params={"path": path, "source": FB_SOURCE})
    async with r:
        if r.status != 200:
            raise HTTPException(r.status, "filebrowser list failed")
        data = await r.json()
    folders = [
        {"name": f["name"], "path": _fb_child_path(path, f["name"]), "type": "folder"}
        for f in data.get("folders", [])
    ]
    files = [
        {"name": f["name"], "path": _fb_child_path(path, f["name"]), "type": "file",
         "size": f.get("size", 0), "modified": f.get("modified")}
        for f in data.get("files", [])
    ]
    return {"path": path, "items": folders + files}

@app.get("/storage/download")
async def storage_download(path: str):
    r = await _fb_call("GET", "/api/resources/download", params={"file": path, "source": FB_SOURCE})
    if r.status != 200:
        r.close()
        raise HTTPException(r.status, "filebrowser download failed")
    filename = path.rsplit("/", 1)[-1] or "download"
    # HTTP headers are Latin-1 only, but filenames can be anything (e.g.
    # Korean) — RFC 5987 ascii fallback + UTF-8 filename* for real clients.
    ascii_name = filename.encode("ascii", "ignore").decode("ascii").strip() or "download"
    disposition = f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(filename)}'
    headers = {"Content-Disposition": disposition}
    # Lets the frontend show "X of Y" progress instead of just "X so far" —
    # StreamingResponse doesn't set this itself since it doesn't know the
    # total length, but filebrowser already told us.
    if content_length := r.headers.get("Content-Length"):
        headers["Content-Length"] = content_length
    # aiohttp releases the connection back to the pool once iter_chunked hits EOF
    return StreamingResponse(
        r.content.iter_chunked(64 * 1024),
        media_type=r.headers.get("Content-Type", "application/octet-stream"),
        headers=headers,
    )

UPLOAD_CHUNK_SIZE = 1024 * 1024  # 1 MiB — keeps peak memory flat regardless of file size

@app.post("/storage/upload")
async def storage_upload(path: str = "/", file: UploadFile = File(...)):
    dest = path.rstrip("/") + "/" + file.filename

    async def chunks():
        while chunk := await file.read(UPLOAD_CHUNK_SIZE):
            yield chunk

    # retry=False: the chunk generator can only be consumed once, so a 401
    # mid-upload (token expiry) fails the upload rather than silently
    # resending an empty body — acceptable given filebrowser tokens are
    # long-lived and this is a prototype.
    r = await _fb_call(
        "POST", "/api/resources",
        params={"path": dest, "source": FB_SOURCE, "override": "true"},
        data=chunks(),
        retry=False,
    )
    async with r:
        if r.status not in (200, 201):
            raise HTTPException(r.status, "filebrowser upload failed")
    return {"ok": True, "path": dest}

@app.post("/storage/mkdir")
async def storage_mkdir(path: str):
    r = await _fb_call("POST", "/api/resources", params={"path": path, "source": FB_SOURCE, "isDir": "true"})
    async with r:
        if r.status not in (200, 201):
            raise HTTPException(r.status, "filebrowser mkdir failed")
    return {"ok": True, "path": path}

@app.delete("/storage/item")
async def storage_delete(path: str):
    # filebrowser's delete is recursive with no warning of its own — a
    # non-empty directory would just silently vanish along with everything
    # in it. Check first and refuse rather than risk that.
    list_r = await _fb_call("GET", "/api/resources", params={"path": path, "source": FB_SOURCE})
    async with list_r:
        if list_r.status == 200:
            info = await list_r.json()
            if info.get("type") == "directory" and (info.get("files") or info.get("folders")):
                raise HTTPException(409, "folder is not empty")

    r = await _fb_call("DELETE", "/api/resources", params={"path": path, "source": FB_SOURCE})
    async with r:
        if r.status not in (200, 204):
            raise HTTPException(r.status, "filebrowser delete failed")
    return {"ok": True}
