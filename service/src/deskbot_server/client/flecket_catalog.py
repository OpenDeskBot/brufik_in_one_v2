"""Public Flecket model metadata and device-bound Key usage."""

import httpx
from pydantic import BaseModel, TypeAdapter

from deskbot_server.model.realtime import FLECKET_API


class Voice(BaseModel):
    id: str
    label: str


class Agent(BaseModel):
    id: str
    name: str
    description: str = ""
    voices: list[Voice]
    default_voice: str | None = None
    input_price_yuan_per_million: str | None
    output_price_yuan_per_million: str | None


class Usage(BaseModel):
    spent_yuan: str
    remaining_yuan: str
    expires_at: str | None
    input_tokens: int
    output_tokens: int


async def _get(path, schema, **kwargs):
    try:
        async with httpx.AsyncClient(timeout=6, follow_redirects=False) as client:
            response = await client.get(f"{FLECKET_API}/{path}", **kwargs)
        if response.status_code in {401, 403} and path == "usage":
            raise ValueError("Flecket 用量查询鉴权失败，请检查 API Key 与绑定设备")
        response.raise_for_status()
        try:
            return schema.dump_python(schema.validate_python(response.json()["data"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Flecket 返回的数据格式异常") from exc
    except httpx.HTTPError as exc:
        raise ValueError("无法读取 Flecket " + ("模型列表" if path == "models" else "用量") + "，请稍后重试") from exc


async def load_models():
    return await _get("models", TypeAdapter(list[Agent]))


async def load_usage(key: str, device_id: str):
    return await _get("usage", TypeAdapter(Usage), headers={"Authorization": "Bearer " + key},
                      params={"deviceId": device_id})
