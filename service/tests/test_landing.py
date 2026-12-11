from pathlib import Path
from shutil import copyfile

from deskbot_server.service import device_data_paths as device_data
from tests.test_controller_auth import _login
from tests.test_controller_auth import api_client as api_client


def test_landing_page(api_client):
    source = Path(__file__).resolve().parents[1] / "data/global/deskbot-face.json"
    target = device_data.global_config_dir() / source.name
    target.parent.mkdir(parents=True, exist_ok=True)
    copyfile(source, target)

    assert api_client.get("/").status_code == 200
    page = api_client.get("/api/pages/").json()
    assert page["template"] == "landing.html"
    assert page["context"]["signed_in"] is False
    idle = next(scene for scene in page["context"]["face_scenes"] if scene["name"] == "idle")
    assert len(idle["frames"]) >= 2
    assert idle["frames"][0]["elements"]["eye_l"]

    view = api_client.get("/static/views.json", params={"page": page["template"]}).json()[page["template"]]
    assert 'id="heroFace"' in view and "face_preview_2c.js" in view
    assert "Flecket Realtime" in view and "MOSS Live" in view
    assert '<deskbot-rom-install>' in view and "rom-install.js" in view
    assert 'href="#firmware"' in view and 'id="firmware"' in view

    _login(api_client)
    assert api_client.get("/api/pages/").json()["context"]["signed_in"] is True
