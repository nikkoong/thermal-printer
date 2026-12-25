from __future__ import annotations

import base64
import io
from pathlib import Path

from PIL import Image

from thermal.config import Config
from thermal.service import create_app


def test_preview_and_mock_print(tmp_path: Path, local_client) -> None:
    config = Config(transport="mock", api_host="127.0.0.1", api_port=8787)
    app = create_app(config=config, mock=True, data_dir=tmp_path)
    with local_client(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["ok"] is True

        payload = {
            "message": "The build is **green**.",
            "title": "BUILD COMPLETE",
            "style": "note",
            "source": "test",
        }
        preview = client.post("/api/preview", json=payload)
        assert preview.status_code == 200
        assert preview.headers["content-type"] == "image/png"
        assert preview.headers["X-Print-Width"] == "384"

        printed = client.post("/api/print", json=payload)
        assert printed.status_code == 200, printed.text
        data = printed.json()
        assert data["ok"] is True
        assert data["job"]["printed"] is True
        assert data["job"]["transport"] == "mock"

        history = client.get("/api/history")
        assert history.status_code == 200
        jobs = history.json()["jobs"]
        assert len(jobs) == 1
        job_id = jobs[0]["id"]

        image = client.get(f"/api/jobs/{job_id}/preview.png")
        assert image.status_code == 200
        assert image.headers["content-type"] == "image/png"


def test_print_without_message_is_422(tmp_path: Path, local_client) -> None:
    config = Config(transport="mock")
    app = create_app(config=config, mock=True, data_dir=tmp_path)
    with local_client(app) as client:
        response = client.post("/api/print", json={"message": ""})
        assert response.status_code == 422


def test_config_and_templates(tmp_path: Path, local_client) -> None:
    config = Config(transport="mock")
    app = create_app(config=config, mock=True, data_dir=tmp_path)
    with local_client(app) as client:
        data = client.get("/api/config").json()
        assert "styles" in data
        assert "note" in data["styles"]
        assert "typography" in data["features"]
        assert "auto_footer" in data["features"]
        assert "photo_mode" in data["features"]

        templates = client.get("/api/templates").json()
        assert len(templates["samples"]) >= 3


def test_typography_drawings_and_fonts(tmp_path: Path, local_client) -> None:
    config = Config(transport="mock")
    app = create_app(config=config, mock=True, data_dir=tmp_path)
    with local_client(app) as client:
        payload = {
            "message": "Hello **world**",
            "title": "STYLED",
            "style": "note",
            "orientation": "vertical",
            "font_size": 22,
            "font_weight": 700,
            "font_underline": True,
            "text_align": "center",
            "darkness": 5,
            "feed_dots": 120,
            "min_height": 300,
            "drawings": [
                {"tool": "ellipse", "points": [[0.2, 0.4], [0.8, 0.9]], "stroke_width": 3},
                {"tool": "text", "points": [[0.1, 0.1]], "text": "label", "font_size": 18},
            ],
        }
        preview = client.post("/api/preview", json=payload)
        assert preview.status_code == 200, preview.text
        assert preview.headers["X-Print-Width"] == "384"
        assert int(preview.headers["X-Print-Height"]) >= 300
        assert preview.headers["X-Print-Darkness"] == "5"
        assert preview.headers["X-Print-Feed"] == "120"

        fonts = client.get("/api/fonts")
        assert fonts.status_code == 200
        assert isinstance(fonts.json()["families"], list)

        blank = client.post("/api/preview", json={"message": "", "min_height": 500})
        assert blank.status_code == 200

        invalid = client.post(
            "/api/preview",
            json={"message": "x", "drawings": [{"tool": "invalid"}]},
        )
        assert invalid.status_code == 422


def test_photo_mode_preview_headers(tmp_path: Path, local_client) -> None:
    buffer = io.BytesIO()
    Image.linear_gradient("L").save(buffer, format="PNG")
    encoded = base64.b64encode(buffer.getvalue()).decode()

    config = Config(transport="mock")
    app = create_app(config=config, mock=True, data_dir=tmp_path)
    with local_client(app) as client:
        payload = {"message": "", "image_base64": encoded, "photo_mode": True}
        photo = client.post("/api/preview", json=payload)
        assert photo.status_code == 200, photo.text
        assert photo.headers["X-Print-Mode"] == "photo"

        payload["photo_mode"] = False
        mono = client.post("/api/preview", json=payload)
        assert mono.status_code == 200, mono.text
        assert mono.headers["X-Print-Mode"] == "mono"
