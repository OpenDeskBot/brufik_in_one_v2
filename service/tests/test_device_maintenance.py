"""USB maintenance uses real developer sessions, SQL transactions and P-256 proofs."""
from unittest.mock import AsyncMock

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils
from sqlalchemy import update

from deskbot_server.auth import device_key
from deskbot_server.dao import user_mapper
from deskbot_server.db.models import Device, DevicePolicy
from deskbot_server.db.transaction import transaction
from deskbot_server.service import device_transfer
from tests.test_controller_auth import _login
from tests.test_controller_auth import api_client as api_client

BASE = "/api/device-maintenance"
DID = "brfk_0123456789ab"
HEADERS = {"X-Deskbot-Maintenance": "1"}


@pytest.fixture
def dev(api_client):
    user_mapper.set_developer("owner", True)
    _login(api_client)
    api_client.headers.update(HEADERS)
    return api_client


def identity():
    private = ec.generate_private_key(ec.SECP256R1())
    public = private.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return private, {"device_id": DID, "public_key": public.hex()}


def signed(client, pair, action):
    private, data = pair
    body = dict(data, action=action)
    if action == "unbind":
        body["binding"] = client.post(BASE + "/inspect", json=data).json()["binding"]
    nonce = client.post(BASE + "/challenge", json=body).json()["nonce"]
    payload = f"deskbot/usb/1|{action}|{DID}|{nonce}".encode()
    r, s = utils.decode_dss_signature(private.sign(payload, ec.ECDSA(hashes.SHA256())))
    return dict(body, nonce=nonce, signature=f"{r:064x}{s:064x}")


def test_maintenance_permissions(api_client):
    for status in (401, 403):
        assert api_client.get(BASE).status_code == status
        assert api_client.get(BASE + "/rom/0.0.11").status_code == status
        assert api_client.get("/api/pages/device-maintenance").status_code == status
        assert api_client.post(BASE + "/auth", headers=HEADERS, json={"strict": False}).status_code == status
        _login(api_client)
    user_mapper.set_developer("owner", True)
    assert api_client.post(BASE + "/auth", json={"strict": True}).status_code == 400
    assert api_client.post(BASE + "/auth", headers={**HEADERS, "Sec-Fetch-Site": "cross-site"},
                           json={"strict": False}).status_code == 400


def test_page_and_rom(dev):
    assert dev.get("/api/pages/device-maintenance").json()["context"]["active_nav"] == "maintenance"
    assert dev.get("/static/device-usb.js").status_code == 200
    assert dev.get(BASE + "/rom/never-published").status_code == 400
    assert dev.get(BASE + "/rom/0.0.6").status_code == 400
    releases = dev.get("/static/rom/index.json").json()
    assert releases
    version = releases[0]["version"]
    manifest = dev.get(BASE + "/rom/" + version).json()
    assert [p["offset"] for p in manifest["images"]] == [0, 0x8000, 0xe000, 0x10000]
    for p in manifest["images"]:
        assert len(dev.get(f"/static/rom/{version}/" + p["path"]).content) == p["size"]


def test_policy_controls_only_new_devices(dev):
    key = identity()[1]["public_key"]
    assert dev.post(BASE + "/auth", json={"strict": "false"}).status_code == 400
    assert dev.post(BASE + "/auth", json={"strict": True}).json()["strict"]
    assert dev.get(BASE).json()["strict"]
    with pytest.raises(ValueError):
        device_key._authorize(DID, "main", key)
    assert not dev.post(BASE + "/auth", json={"strict": False}).json()["strict"]
    with pytest.raises(ValueError):
        device_key._authorize(DID, "camera", key)
    device_key._authorize(DID, "main", key)
    assert dev.post(BASE + "/auth", json={"strict": True}).json()["registered"] == 0
    with pytest.raises(ValueError):
        device_key._authorize(DID, "main", key)
    assert not dev.post(BASE + "/auth", json={"strict": False}).json()["strict"]
    with pytest.raises(ValueError):
        device_key._authorize(DID, "main", identity()[1]["public_key"])
    device_key._authorize(DID, "camera", key)
    device_key._store(DID, None)
    with pytest.raises(ValueError):
        device_key._authorize(DID, "main", key)


def test_upgrade_requires_separate_enrollment_and_claim(dev):
    pair = identity()
    key = pair[1]["public_key"]
    old = DID + "1234"
    old_data = dict(pair[1], device_id=old)
    assert dev.post(BASE + "/challenge", json=dict(old_data, action="enroll")).status_code == 400
    with pytest.raises(ValueError):
        device_key._authorize(old, "main", key)
    device_key._store(old, key)
    with transaction() as tx:
        tx.execute(update(Device).filter_by(device_id=old).values(owner_user_id="owner", display_name="原设备"))
        tx.add(DevicePolicy(device_id=old, factory_flecket='{"model":"previous"}'))
    assert dev.post(BASE + "/auth", json={"strict": True}).json()["strict"]
    with pytest.raises(ValueError):
        device_key._authorize(DID, "main", key)
    new = dev.post(BASE + "/complete", json=signed(dev, pair, "enroll")).json()
    assert new["registered"] and new["awaiting_claim"] and not new["bound"]
    device_key._authorize(DID, "main", key)
    assert dev.post(BASE + "/inspect", json=old_data).status_code == 400
    for action in ("reset", "unbind"):
        assert dev.post(BASE + "/challenge", json=dict(old_data, action=action, binding="a" * 64)).status_code == 400
    with transaction() as tx:
        assert tx.query(Device).filter_by(device_id=old).one().display_name == "原设备"
        assert tx.get(DevicePolicy, old).factory_flecket == '{"model":"previous"}'
        assert tx.get(DevicePolicy, DID).factory_flecket is None


def test_proof_is_single_use_and_scoped(dev):
    pair = identity()
    assert dev.post(BASE + "/inspect", json=dict(pair[1], public_key="bad")).status_code == 400
    for change in ({"signature": "0" * 128}, {"action": "reset"}, {"nonce": "0" * 64}):
        proof = signed(dev, pair, "enroll")
        assert dev.post(BASE + "/complete", json={**proof, **change}).status_code == 400
        assert dev.post(BASE + "/complete", json=proof).status_code == 400
    assert dev.get(BASE).json()["registered"] == 0
    proof = signed(dev, pair, "enroll")
    assert dev.post(BASE + "/complete", json=proof).json()["awaiting_claim"]
    assert dev.post(BASE + "/complete", json=proof).status_code == 400
    assert dev.post(BASE + "/complete", json=signed(dev, pair, "enroll")).json()["registered"]
    other = identity()
    assert dev.post(BASE + "/inspect", json=other[1]).json()["conflict"]
    assert dev.post(BASE + "/complete", json=signed(dev, other, "enroll")).status_code == 400
    assert dev.post(BASE + "/inspect", json=pair[1]).json()["registered"]


def test_reset_is_local_unbind_clears_owner_preserving_credentials(dev, monkeypatch):
    monkeypatch.setattr(device_transfer, "stop_runtime", AsyncMock())
    pair = identity()
    assert dev.post(BASE + "/complete", json=signed(dev, pair, "enroll")).json()["registered"]
    with transaction() as tx:
        tx.execute(update(Device).filter_by(device_id=DID).values(owner_user_id="owner", display_name="private"))
        tx.get(DevicePolicy, DID).awaiting_claim = False
    assert dev.post(BASE + "/complete", json=signed(dev, identity(), "unbind")).status_code == 400
    assert dev.post(BASE + "/complete", json=signed(dev, pair, "reset")).json()["bound"]
    with transaction() as tx:
        assert tx.query(Device).filter_by(device_id=DID).one().display_name == "private"
    stale = signed(dev, pair, "unbind")
    with transaction() as tx:
        tx.execute(update(Device).filter_by(device_id=DID).values(owner_user_id="other"))
    assert dev.post(BASE + "/complete", json=stale).status_code == 400
    device_transfer.stop_runtime.assert_not_awaited()
    result = dev.post(BASE + "/complete", json=signed(dev, pair, "unbind")).json()
    assert result["registered"] and result["awaiting_claim"] and not result["bound"]
    with transaction() as tx:
        assert tx.query(Device).filter_by(device_id=DID).one().display_name == DID
    assert dev.post(BASE + "/challenge", json=dict(pair[1], action="unbind", binding="")).status_code == 400
    device_transfer.stop_runtime.assert_awaited_once_with(DID)


def test_deployment_default_and_persistent_override(dev, monkeypatch):
    from deskbot_server.db import init_database
    from deskbot_server.db.engine import reset_engine

    monkeypatch.setattr(device_key, "get_config", lambda: {"server": {"device_auth": "strict"}})
    assert dev.get(BASE).json()["strict"]
    assert not dev.post(BASE + "/auth", json={"strict": False}).json()["strict"]
    reset_engine()
    init_database()
    assert not dev.get(BASE).json()["strict"]


def test_expired_proof_and_other_developer_cannot_enroll(dev, monkeypatch):
    from types import SimpleNamespace

    from deskbot_server.service import device_maintenance

    pair = identity()
    proof = signed(dev, pair, "enroll")
    user_mapper.set_developer("other", True)
    _login(dev, "other")
    assert dev.post(BASE + "/complete", json=proof).status_code == 400
    _login(dev)
    monkeypatch.setattr(device_maintenance, "time", SimpleNamespace(monotonic=lambda: float("inf")))
    assert dev.post(BASE + "/complete", json=proof).status_code == 400
    assert dev.get(BASE).json()["registered"] == 0

def test_usb_guest_unbind_and_explicit_enrollment(dev, monkeypatch):
    monkeypatch.setattr(device_transfer, "stop_runtime", AsyncMock())
    pair = identity()
    key = pair[1]["public_key"]
    dev.post(BASE + "/auth", json={"strict": False})
    device_key._authorize(DID, "main", key)
    with transaction() as tx:
        tx.execute(update(Device).filter_by(device_id=DID).values(owner_user_id="owner"))
    assert dev.post(BASE + "/complete", json=signed(dev, identity(), "unbind")).status_code == 400
    assert dev.post(BASE + "/complete", json=signed(dev, identity(), "enroll")).status_code == 400
    result = dev.post(BASE + "/complete", json=signed(dev, pair, "unbind")).json()
    assert result["guest"] and not result["registered"] and not result["bound"]
    device_key._authorize(DID, "main", key)
    result = dev.post(BASE + "/complete", json=signed(dev, pair, "enroll")).json()
    assert result["registered"] and not result["guest"] and not result["bound"]
    assert dev.post(BASE + "/auth", json={"strict": True}).json()["registered"] == 1
    device_key._authorize(DID, "main", key)
