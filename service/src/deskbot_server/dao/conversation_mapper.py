"""Device conversation selection; independent of existing ASR/LLM/TTS fields."""

from deskbot_server.dao.decorators import select_one, update


@select_one("SELECT conversation_provider, conversation_param, activated_at FROM devices WHERE device_id=:device_id")
def get_conversation(device_id: str) -> dict | None:
    """Read device conversation settings."""


@update("UPDATE devices SET conversation_provider=:provider, conversation_param=:params WHERE device_id=:device_id")
def set_conversation(device_id: str, provider: str, params: str) -> int:
    """Atomically replace selection and parameters."""


@update("""
    UPDATE devices SET conversation_provider=:provider, conversation_param=:params
    WHERE device_id=:device_id AND conversation_param IS :previous AND conversation_provider IS :old_provider
""")
def update_conversation(device_id: str, provider: str, params: str, previous: str | None, old_provider: str) -> int:
    """Reject simultaneous edits to either provider's settings."""
