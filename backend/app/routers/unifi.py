from fastapi import APIRouter, Depends, HTTPException
from ..services.unifi import UniFiClient, from_config
from ..services.auth import get_current_user

router = APIRouter(prefix="/api/unifi", tags=["unifi"], dependencies=[Depends(get_current_user)])


def _get_client() -> UniFiClient:
    client = from_config()
    if not client:
        raise HTTPException(status_code=503, detail="UniFi not configured")
    return client


@router.get("/clients")
async def get_clients():
    client = _get_client()
    try:
        return await client.get_clients()
    finally:
        await client.close()


@router.get("/devices")
async def get_devices():
    client = _get_client()
    try:
        return await client.get_devices()
    finally:
        await client.close()


@router.get("/networks")
async def get_networks():
    client = _get_client()
    try:
        return await client.get_networks()
    finally:
        await client.close()


@router.get("/devices/{mac}/ports")
async def get_port_stats(mac: str):
    client = _get_client()
    try:
        return await client.get_port_stats(mac)
    finally:
        await client.close()
