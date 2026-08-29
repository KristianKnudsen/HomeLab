import os

from fastapi import APIRouter, Depends
from asusrouter import AsusRouter, AsusData
from asusrouter.modules.client import ConnectionState

from .security import User, require_admin

router = APIRouter(prefix="/clients", tags=["clients"])

asus = AsusRouter(
    hostname=os.environ["ROUTER_HOST"],
    username=os.environ["ROUTER_USER"],
    password=os.environ["ROUTER_PASS"],
    use_ssl=False,
)


@router.get("/list")
async def get_clients(user: User = Depends(require_admin)):
    await asus.async_connect()
    clients = await asus.async_get_data(AsusData.CLIENTS)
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
