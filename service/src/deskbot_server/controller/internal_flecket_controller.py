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
    except KeyError as exc:
        raise HTTPException(404, "device_not_found") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"ok": True, "device_id": device_id, "model": settings.model, "voice": settings.voice}
