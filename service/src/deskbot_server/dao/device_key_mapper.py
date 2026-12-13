from deskbot_server.dao.decorators import select_one, update


@select_one("SELECT device_id, public_key FROM device_keys WHERE device_id=:device_id")
def get_key(device_id: str) -> dict | None:
    """Return only the enrolled verification key."""


@update("""
    INSERT INTO device_keys(device_id, public_key) VALUES (:device_id, :public_key)
    ON CONFLICT(device_id) DO UPDATE SET public_key=excluded.public_key
    WHERE device_keys.public_key != excluded.public_key
""")
def set_key(device_id: str, public_key: str) -> int:
    """Identical enrollments leave active connections untouched."""


@update("DELETE FROM device_keys WHERE device_id=:device_id")
def remove_key(device_id: str) -> int:
    """Revoke without losing device ownership or data."""
