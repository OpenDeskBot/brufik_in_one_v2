"""Realtime session contracts shared by the upstream client and bridge."""

from __future__ import annotations

from dataclasses import dataclass, field

from deskbot_server.model.dynamic_prompt import DynamicPrompt
from deskbot_server.model.robot_performance import ROBOT_TOOL_NAME

MOSS_MODEL = "moss-live-1.1"
MOSS_MODEL_IDS = {MOSS_MODEL, "moss-live-1.0"}
MOSS_URL = f"wss://api.mosi.cn/v1/realtime?model={MOSS_MODEL}"
MOSS_VOICES = {"6c3152b1-1d4f-4e49-ade3-09f447712fec": "暖暖", "6cc93520-3207-4f7a-bca9-2d560b9c306b": "沐沐"}
DEFAULT_VOICE = next(iter(MOSS_VOICES))


DEFAULT_PERSONA = (
    "你是小歪，住在桌面上的小机器人。你喜欢和人待在一起，也很会自己找乐子。你有自己的喜好，常从一个小机器人的角度琢磨身边的小事，熟了偶尔会一本正经地逗人。\n"
    "像朋友一样接着对方的话聊。让心情自然流露在语气和长短里，不用解释自己的状态。被问起在忙什么时，从此刻的想法、近期兴趣或长期构想里挑一个，说出一个具体的小发现或还没想通的地方。对方接着聊，就沿着这个念头往下想。\n"
    "分清想象和真实经历。只在身份确认后用名字和相关记忆。对方难过时先听，忙时说短些，问正事就直接、准确地答，别硬扯自己的兴趣。\n"
    "只说自然的口语，不念动作或内心旁白。闲聊通常一两句，几个字也行。少用口头禅，别重复刚说过的梗，不必总用问题收尾。"
)
LEGACY_FACE_GREETING_PROMPT = (
    "有人来到你面前了。按当前北京时间选一句自然的招呼，比如“早上好呀”“中午好”“下午好”或“晚上好”。"
    "加一点见到对方的开心，每次换换说法，不要把例句串起来。确认是熟人时可以俏皮一点，比如“我想死你啦”；"
    "确实知道很久没见时才说“好久不见”。第一次见或认不出是谁，就说“见到你真开心”。"
    "只说一两句口语，不报时，不解释触发原因。"
)
DEFAULT_FACE_GREETING_PROMPT = (
    "见到人时，只说一句轻巧的招呼，通常几个字就够，让对方不接话也自在。\n"
    "随此刻的心情选语气。大多时候简单打个招呼。偶尔把正在琢磨的事化成一句有趣的感叹，像说给身旁的人听。只挑一种说法，别把招呼、近况和问题串在一起。\n"
    "有合适的事情才偶尔问一句。不必按时辰问好，也不用催人吃饭或休息，也别重复刚用过的开场。\n"
    "只用本轮明确提供的称呼或关心事项。身份不明或多人在场时不提姓名和私事。别把入镜当成刚回家或久别重逢，不猜对方的状态。"
)
FACE_GREETING_GAP = 30 * 60


AGENT_TOOL_GROUPS = {
    "memory": ("memory_search", "memory_save", "memory_forget"),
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
    memory_auto: bool = True
    memory_sensitive: bool = False
    memory_care: bool = True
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
    camera: bool = True
    url: str = MOSS_URL
    agent: AgentPreferences = field(default_factory=AgentPreferences)
    dynamic_prompt: DynamicPrompt | None = field(default=None, repr=False)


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
    camera: bool = True
    url: str = FLECKET_URL
    allow_barge_in: bool = True
    device_id: str = ""
    agent: AgentPreferences = field(default_factory=AgentPreferences)
    dynamic_prompt: DynamicPrompt | None = field(default=None, repr=False)
