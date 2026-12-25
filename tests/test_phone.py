from __future__ import annotations

import json

import pytest

from thermal.config import Config
from thermal.service import create_app

KEY = "test-key"


@pytest.fixture
def app(tmp_path):
    config = Config(transport="mock", access_key=KEY)
    return create_app(config=config, mock=True, data_dir=tmp_path)


def test_unpaired_devices_are_locked_out(app, remote_client) -> None:
    client = remote_client(app)
    assert client.get("/").status_code == 401
    assert client.get("/app.js").status_code == 401
    assert client.get("/?key=wrong").status_code == 401
    assert client.post("/api/print", json={"message": "hi"}).status_code == 401
    assert client.get("/api/health", headers={"X-Thermal-Key": "wrong"}).status_code == 401


def test_no_key_configured_means_no_remote_access(tmp_path, remote_client) -> None:
    client = remote_client(create_app(config=Config(), mock=True, data_dir=tmp_path))
    assert client.get("/?key=").status_code == 401
    assert client.get("/api/health", headers={"X-Thermal-Key": ""}).status_code == 401


def test_proxied_or_rebound_hosts_are_not_local(app, local_client) -> None:
    response = local_client(app).get("/api/health", headers={"Host": "evil.example"})
    assert response.status_code == 401


def test_pairing_link_lets_a_phone_print(app, remote_client) -> None:
    client = remote_client(app)
    page = client.get(f"/?key={KEY}")
    assert page.status_code == 200
    assert "key=" not in str(page.url)
    assert client.post("/api/print", json={"message": "hi"}).status_code == 200
    assert client.get("/manifest.webmanifest").json()["start_url"] == f"/?key={KEY}"


def test_shortcuts_can_use_the_header(app, remote_client) -> None:
    response = remote_client(app).post(
        "/api/print", json={"message": "hi"}, headers={"X-Thermal-Key": KEY}
    )
    assert response.status_code == 200


def test_phones_cannot_manage_access_or_read_the_key(app, remote_client) -> None:
    client = remote_client(app)
    client.headers["X-Thermal-Key"] = KEY
    assert client.get("/api/phone").status_code == 403
    assert client.post("/api/phone", json={"enabled": True}).status_code == 403
    config = client.get("/api/config")
    assert KEY not in config.text
    assert config.json()["local"] is False


def test_reset_locks_out_paired_phones(app, local_client, remote_client, monkeypatch) -> None:
    async def start(_self) -> None:
        return None

    monkeypatch.setattr("thermal.phone.PhoneServer.start", start)
    phone = remote_client(app)
    phone.get(f"/?key={KEY}")
    assert phone.get("/api/health").status_code == 200
    local_client(app).post("/api/phone", json={"enabled": True, "reset": True})
    assert phone.get("/api/health").status_code == 401


def test_saving_a_setting_keeps_mock_mode_out_of_the_file(app, local_client, private_config) -> None:
    client = local_client(app)
    assert client.patch("/api/config", json={"darkness": 4}).status_code == 200
    assert client.get("/api/config").json()["config"]["darkness"] == 4
    assert json.loads(private_config.read_text()) == {"darkness": 4}
    assert private_config.stat().st_mode & 0o077 == 0
    assert client.patch("/api/config", json={"darkness": 6}).status_code == 422
