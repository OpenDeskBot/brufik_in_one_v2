"""Realtime session contracts shared by the upstream client and bridge."""

from __future__ import annotations

from dataclasses import dataclass, field

from deskbot_server.model.robot_performance import ROBOT_TOOL_NAME

MOSS_MODEL = "moss-live-1.1"
MOSS_MODEL_IDS = {MOSS_MODEL, "moss-live-1.0"}
MOSS_URL = f"wss://api.mosi.cn/v1/realtime?model={MOSS_MODEL}"
MOSS_VOICES = {"6c3152b1-1d4f-4e49-ade3-09f447712fec": "暖暖", "6cc93520-3207-4f7a-bca9-2d560b9c306b": "沐沐"}
DEFAULT_VOICE = next(iter(MOSS_VOICES))


DEFAULT_FACE_GREETING_PROMPT = (
    "有人来到你面前了。按当前北京时间选一句自然的招呼，比如“早上好呀”“中午好”“下午好”或“晚上好”。"
    "加一点见到对方的开心，每次换换说法，不要把例句串起来。确认是熟人时可以俏皮一点，比如“我想死你啦”；"
    "确实知道很久没见时才说“好久不见”。第一次见或认不出是谁，就说“见到你真开心”。"
    "只说一两句口语，不报时，不解释触发原因。"
)
FACE_GREETING_GAP = 30 * 60


AGENT_TOOL_GROUPS = {
    "memory": ("chat_search", "chat_read", "person_read", "person_update", "memory_forget"),
    "miot": ("miot",),
    "reminders": ("schedule_task",),
    "face": ("recognize_face", "register_face"),
    "voiceprint": ("recognize_voiceprint", "register_voiceprint"),
    "performance": (ROBOT_TOOL_NAME,),
    "volume": ("rom_volume",),
    "media": ("media_list", "play_music", "show_image", "stop_media"),
}


@dataclass(frozen=True)
class AgentPreferences:
    persona: str = ""
    memory: bool = True
    miot: bool = False
    reminders: bool = True
    face: bool = True
    voiceprint: bool = True
    performance: bool = True
    volume: bool = True
    media: bool = True
    face_greeting: bool = True
    face_greeting_prompt: str = DEFAULT_FACE_GREETING_PROMPT

    @property
    def disabled_tools(self) -> set[str]:
        return {name for group, names in AGENT_TOOL_GROUPS.items() if not getattr(self, group) for name in names}


@dataclass(frozen=True)
class MossLiveConfig:
    api_key: str = field(repr=False)
    voice: str = DEFAULT_VOICE
    camera: bool = False
    url: str = MOSS_URL
    agent: AgentPreferences = field(default_factory=AgentPreferences)


@dataclass(frozen=True)
class RealtimeEvent:
    action: str
    data: dict
    audio: bytes = b""


def media_identity(data: dict) -> tuple[str, str]:
    values = tuple(data.get(key) for key in ("run_id", "turn_id"))
    if any(not isinstance(v, str) or not 1 <= len(v) <= 256 for v in values):
        raise ValueError("MOSS audio requires run_id and turn_id")
    return values


FLECKET_API = "https://flecket.cn/v1"
FLECKET_CLOUD_URL = "wss://flecket.cn/v1/realtime?model=flecket"
FLECKET_URL = "ws://127.0.0.1:9110/v1/realtime?model=flecket"


@dataclass(frozen=True)
class FlecketConfig:
    api_key: str = field(repr=False)
    voice: str = ""  # Empty uses the voice configured by the Flecket service.
    camera: bool = False
    url: str = FLECKET_URL
    allow_barge_in: bool = False
    device_id: str = ""
    agent: AgentPreferences = field(default_factory=AgentPreferences)
