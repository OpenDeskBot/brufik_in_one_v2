"""Public Flecket model metadata."""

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


async def load_models():
    try:
        async with httpx.AsyncClient(timeout=6, follow_redirects=False) as client:
            response = await client.get(f"{FLECKET_API}/models")
        response.raise_for_status()
    except httpx.HTTPError as exc:
        raise ValueError("无法读取 Flecket 模型列表，请稍后重试") from exc
    schema = TypeAdapter(list[Agent])
    try:
        return schema.dump_python(schema.validate_python(response.json()["data"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Flecket 返回的数据格式异常") from exc
