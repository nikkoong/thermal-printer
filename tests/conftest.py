from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def private_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Never touch the developer's real config file."""
    path = tmp_path / "config" / "config.json"
    monkeypatch.setattr("thermal.config.CONFIG_PATH", path)
    return path


@pytest.fixture
def local_client() -> Callable[[FastAPI], TestClient]:
    """A browser on the computer running the service."""
    return lambda app: TestClient(
        app, base_url="http://127.0.0.1:8787", client=("127.0.0.1", 50000)
    )


@pytest.fixture
def remote_client() -> Callable[[FastAPI], TestClient]:
    """A phone on the same network."""
    return lambda app: TestClient(
        app, base_url="http://192.168.1.20:8788", client=("192.168.1.30", 50000)
    )
