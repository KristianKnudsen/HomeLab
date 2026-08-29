import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv

# Must run before any sibling module is imported — several of them (e.g.
# filebrowser_client) read os.environ at import time, so .env has to be
# loaded into the process environment first.
load_dotenv()

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import admin_users
from . import auth
from . import clients
from . import db
from . import security
from . import storage
from .filebrowser_client import fb_mkdir

ROOT     = Path(__file__).parent.parent
FRONTEND = ROOT / "frontend"
ASSETS   = ROOT / "assets"


@asynccontextmanager
async def lifespan(app: FastAPI):
    await asyncio.to_thread(db.init_db)
    if await asyncio.to_thread(db.count_users) == 0:
        # Only ever consulted once, on a fresh database — changing these
        # in .env later has no effect on an existing install.
        username = os.environ["ADMIN_USERNAME"]
        password = os.environ["ADMIN_PASSWORD"]
        await asyncio.to_thread(db.create_user, username, security.hash_password(password), "admin")
    # Member folders live under here (see security.resolve_scope) — make
    # sure it exists even before any member account does.
    await fb_mkdir(security.USERS_ROOT, ignore_existing=True)
    yield


# docs_url/redoc_url/openapi_url disabled — this is a private home dashboard
# with no third-party API consumers, so there's no reason to hand anyone
# who finds it a complete, unauthenticated map of every endpoint and
# request/response shape (including admin routes) via /docs or /openapi.json.
app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/ui", StaticFiles(directory=FRONTEND), name="frontend")
app.include_router(auth.router)
app.include_router(admin_users.router)
app.include_router(clients.router)
app.include_router(storage.router)

# / and /ui/* intentionally stay unauthenticated — they only ever serve the
# static app shell (HTML/CSS/JS), never user data. The real authorization
# boundary is the API layer below, which a client-side-only gate could
# never provide on its own.

@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return FileResponse(ASSETS / "dharma_wheel_32x32.png", media_type="image/png")

@app.get("/favicon.svg", include_in_schema=False)
async def favicon_svg():
    return FileResponse(ASSETS / "dharma_wheel_thick_rim.svg", media_type="image/svg+xml")

@app.get("/")
def home():
    return FileResponse(FRONTEND / "index.html")

# Client-side-routed page URLs — each just serves the same app shell as "/"
# so a refresh or a direct link lands on the right screen instead of 404ing.
# The router in index.html reads location.pathname to pick the page; the
# real access control still happens at the API layer (see auth.py,
# admin_users.py, clients.py, storage.py), same as "/".
for _page_path in ("/storage", "/camerafeed", "/clients", "/users"):
    app.add_api_route(_page_path, home, methods=["GET"], include_in_schema=False)
