import hashlib
import json
import zipfile
from io import BytesIO
from unittest.mock import AsyncMock, Mock

import pytest
from PIL import Image

from deskbot_server.dao.face_asset_catalog import find_face_asset
from deskbot_server.dao.face_design_store import build_face_expression_catalog
from deskbot_server.dao.face_install_store import check_archive, installed
from deskbot_server.model.pb_seq import PlaybackOutcome, PlaybackStatus
from deskbot_server.service.device_bootstrap_service import DeviceBootstrapService
from deskbot_server.service.device_ws_service import DeviceWsService
from deskbot_server.web.blueprints.face_library_bp import GUIDE
from tests.test_controller_auth import _login
from tests.test_controller_auth import api_client as api_client


def source():
    return json.loads(GUIDE.read_text().split("```json\n", 1)[1].split("```")[0])


def archive(doc, extra=None):
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("deskbot-face.json", json.dumps(doc))
        for path, data in (extra or {}).items():
            z.writestr(path, data)
    return buf.getvalue()


@pytest.mark.parametrize("failure", ["zip", "path", "image", "mouth", "servo", "ms", "alias", "color", "idle"])
def test_rejects_invalid_archive(failure):
    doc = source()
    extras = {}
    if failure == "path":
        extras["../art.png"] = b"x"
    if failure == "image":
        extras["assets/photo.png"] = b"x"
    if failure == "mouth":
        doc["lipsync"]["closed_phoneme"] = "missing"
    if failure == "servo":
        doc["idle"]["clips"][0]["servo"] = [{"xm":0,"ym":0,"x":190,"y":90,"ms":500}]
    if failure == "ms":
        doc["emotions"][0]["frames"][0]["ms"] = 10
    if failure == "alias":
        doc["emotions"][0]["alias"] = ["idle"]
    if failure == "color":
        doc["emotions"][0]["frames"][0]["elements"]["mouth"][0]["c"] = 65536
    if failure == "idle":
        doc["idle"]["clips"][0]["anim_id"] = "missing"
    with pytest.raises(ValueError):
        check_archive(b"bad" if failure == "zip" else archive(doc,extras))


def test_install_uses_validated_bytes_and_device_receipt(api_client, monkeypatch):
    prefix = "/api/face-library/"
    assert api_client.get(prefix+"guide").status_code == 401
    _login(api_client, current_device_id="device-owner")
    assert api_client.get(prefix+"guide").content == GUIDE.read_bytes()
    example = api_client.get(prefix+"example")
    assert example.status_code == 200 and check_archive(example.content).library["idle"]
    image = BytesIO()
    Image.new("RGB",(1,1)).save(image,"PNG")
    data = archive(source(),{"assets/guide.png":image.getvalue()})
    headers = {"Content-Type":"application/zip","X-Deskbot-Device":"device-owner"}
    def post(route,params=None,blob=data):
        return api_client.post(prefix+route,params=params,headers=headers,content=blob)
    checked = post("check").json()
    assert checked["images"] == ["assets/guide.png"]
    args = {"digest":checked["digest"],"device":"device-owner"}
    version = checked["library"]["version"]
    hub = Mock()
    monkeypatch.setattr(DeviceWsService,"instance",staticmethod(lambda: hub))
    hub.send_and_wait = AsyncMock(return_value=PlaybackOutcome(PlaybackStatus.COMPLETED))
    assert post("preview",{**args,"kind":"phonemes","name":"sil"}).json()["played"]
    device,seq = hub.send_and_wait.await_args.args
    assert device == "device-owner" and set(seq.entries[0].anim[0].elements) == {"mouth"}
    assert installed(device) is None
    assert post("install",{**args,"device":"device-other"}).status_code == 403
    assert post("install",{**args,"digest":"different"}).status_code == 409
    invalid = post("install",args,b"bad")
    assert invalid.status_code == 422 and "ZIP" in invalid.json()["error"]
    assert installed(device) is None
    hub.rom_command = AsyncMock(return_value={"ok":True})
    assert post("install",{**args,"restart":"true"}).json()["assigned"] == version
    hub.rom_command.assert_awaited_once_with(device,"reload_face_pack",{"version":version})
    meta = DeviceBootstrapService().bootstrap(device)["face_pack"]
    assert "device_id=" not in meta["url"]  # Reserved query key in the ROM endpoint resolver.
    response = api_client.get(meta["url"])
    assert response.status_code == 200 and response.json()["library"]["version"] == version
    assert hashlib.sha256(response.content).hexdigest() == meta["sha256"]
    assert find_face_asset("idle",device)[1] == version
    assert [row["name"] for row in build_face_expression_catalog(device_id=device)["emotions"]] == ["idle"]
    assert find_face_asset("angry",device) is None
    assert DeviceBootstrapService().bootstrap("device-other")["face_pack"]["version"] != version
    hub.snapshot.return_value = [{"device_id":device,"online":True,"anim_version":"previous"}]
    assert api_client.get(prefix+"status",headers=headers).json()["active"] != version
    hub.snapshot.return_value[0]["anim_version"] = version
    assert api_client.get(prefix+"status",headers=headers).json()["active"] == version

    hub.send_and_wait.return_value = PlaybackOutcome(PlaybackStatus.DROPPED, reason="device_unavailable")
    failed_preview = post("preview", {**args, "kind": "assets", "name": "idle"})
    assert failed_preview.status_code == 409 and installed(device).library["version"] == version

    updated_doc = source()
    updated_doc["idle"]["after_ms"] = 4500
    updated_doc["emotions"][0]["frames"][0]["ms"] = 230
    updated = archive(updated_doc)
    updated_check = post("check", blob=updated).json()
    assert post("install", args, updated).status_code == 409
    assert installed(device).library["version"] == version
    result = post("install", {"device": device, "digest": updated_check["digest"]}, updated)
    assert result.json()["assigned"] == updated_check["library"]["version"] != version
    assert installed(device).library["idle"]["after_ms"] == 4500
    assert installed(device).images == []
    assert api_client.get(meta["url"]).status_code == 404
