"""Device conversation selection; independent of existing ASR/LLM/TTS fields."""

from deskbot_server.dao.decorators import select_one, update


@select_one("SELECT conversation_provider, conversation_param, agent_roles FROM devices WHERE device_id=:device_id")
def get_conversation(device_id: str) -> dict | None:
    """Read device conversation settings."""


@update("UPDATE devices SET conversation_provider=:provider, conversation_param=:params WHERE device_id=:device_id")
def set_conversation(device_id: str, provider: str, params: str) -> int:
    """Atomically replace selection and parameters."""


@update("""
    UPDATE devices SET agent_roles=:roles
    WHERE device_id=:device_id AND agent_roles IS :previous
""")
def replace_roles(device_id: str, previous: str | None, roles: str) -> int:
    """Compare and swap the device's role list without overwriting concurrent changes."""


@update("""
    UPDATE devices SET conversation_provider=:provider, conversation_param=:params
    WHERE device_id=:device_id AND conversation_param IS :previous AND conversation_provider IS :old_provider
""")
def update_conversation(device_id: str, provider: str, params: str, previous: str | None, old_provider: str) -> int:
    """Reject simultaneous edits to either provider's settings."""


@update("""
    UPDATE devices SET conversation_param=:params, agent_roles=:roles
    WHERE device_id=:device_id AND conversation_provider IS :provider
      AND conversation_param IS :previous AND agent_roles IS :previous_roles
""")
def update_flecket_settings(device_id: str, params: str, roles: str | None, provider: str,
                            previous: str | None, previous_roles: str | None) -> int:
    """Apply the profile and active Flecket role together, checking both snapshots."""
