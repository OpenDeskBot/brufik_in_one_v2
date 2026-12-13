from deskbot_server.dao import user_mapper
from tests.test_controller_auth import _login
from tests.test_controller_auth import api_client as api_client


def test_get_empty_then_post_roundtrip(api_client):
    user_mapper.set_developer("owner", True)
    _login(api_client)
    url = "/api/emotion_expr_map?device_id=device-owner"
    initial = api_client.get(url).json()
    assert initial["ok"] and initial["map"] == {}

    mapping = {"happy": "smile"}
    saved = api_client.post(url, json={"map": mapping})
    assert saved.status_code == 200 and saved.json()["ok"]
    assert api_client.get(url).json()["map"] == mapping

    _login(api_client, user_id="other")
    assert api_client.get(url).status_code == 403
    assert api_client.get("/api/emotion_expr_map?device_id=device-other").json()["map"] == {}
