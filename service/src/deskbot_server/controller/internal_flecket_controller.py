"""Device-scoped Flecket provisioning for trusted server callers."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from deskbot_server.controller.decorators import access
from deskbot_server.controller.decorators.http import SopAPIRoute
from deskbot_server.service.conversation_service import provision_flecket

router = APIRouter(route_class=SopAPIRoute, include_in_schema=False)


class FlecketSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str
    api_key: SecretStr
    voice: str = Field(max_length=128)


@router.put("/api/internal/devices/{device_id}/flecket")
@access("flecket_provisioning")
async def set_device_flecket(device_id: str, settings: FlecketSettings):
    try:
        await provision_flecket(device_id, settings.model, settings.api_key.get_secret_value(), settings.voice)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"ok": True, "device_id": device_id, "model": settings.model, "voice": settings.voice}


class DeviceKeySettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    public_key: str = Field(pattern=r"^04[0-9a-f]{128}$")


@router.put("/api/internal/devices/{device_id}/key")
@access("flecket_provisioning")
async def enroll_device_key(device_id: str, settings: DeviceKeySettings):
    from deskbot_server.auth.device_key import provision_key
    try:
        changed = await provision_key(device_id, settings.public_key)
    except ValueError as exc:
        raise HTTPException(422, "无效的设备 ID 或 P-256 公钥") from exc
    return {"ok": True, "device_id": device_id, "changed": changed}


@router.delete("/api/internal/devices/{device_id}/key")
@access("flecket_provisioning")
async def revoke_device_key(device_id: str):
    from deskbot_server.auth.device_key import provision_key
    return {"ok": True, "device_id": device_id, "changed": await provision_key(device_id, None)}
