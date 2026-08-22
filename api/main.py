import os
from pathlib import Path
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from asusrouter import AsusRouter, AsusData
from asusrouter.modules.client import ConnectionState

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
