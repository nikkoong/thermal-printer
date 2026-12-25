from __future__ import annotations

import json

import pytest
from PIL import Image

from thermal import protocol
from thermal.config import Config
from thermal.darkness import LEVELS
from thermal.render import PrintRequest, TextStyle, render
from thermal.transports import Mxw01BleTransport


def _ink(darkness: int) -> int:
    request = PrintRequest(
        message="Solid text", darkness=darkness, auto_footer=False, text=TextStyle(size=24)
    )
    return render(request).image.convert("L").histogram()[0]


def test_each_level_is_at_least_as_heavy_and_hot() -> None:
    ink = [_ink(number) for number in LEVELS]
    heat = [item.heat for item in LEVELS.values()]
    assert ink == sorted(ink) and ink[2] > ink[1]
    assert heat == sorted(heat) and heat[-1] <= 150


def test_default_is_dark_even_with_an_old_config(private_config) -> None:
    private_config.parent.mkdir(parents=True)
    private_config.write_text(json.dumps({"density": 1}))
    assert Config.load(private_config).darkness == 3


def test_text_beside_a_photo_is_solid() -> None:
    photo = Image.linear_gradient("L")
    image = render(PrintRequest(message="Caption", image=photo, auto_footer=False)).image
    assert image.mode == "L"
    # The caption is above the photo.
    assert set(image.crop((0, 0, 384, 30)).tobytes()) == {0, 255}
    assert len(set(image.tobytes())) > 8


@pytest.mark.parametrize(("darkness", "heat"), [(None, 115), (1, 75), (5, 150)])
async def test_mxw01_receives_the_heat(monkeypatch, darkness, heat) -> None:
    transport = Mxw01BleTransport(Config())
    sent: dict[int, bytes] = {}

    async def send(command: int, data: bytes = b"") -> None:
        sent[command] = data

    async def nothing(*_args, **_kwargs) -> None:
        return None

    monkeypatch.setattr(Mxw01BleTransport, "connected", True)
    monkeypatch.setattr(transport, "_send_frame", send)
    monkeypatch.setattr(transport, "_wait_for", nothing)
    monkeypatch.setattr(transport, "_write_data", nothing)
    await transport.print_image(Image.new("1", (384, 4), 1), darkness=darkness)
    assert sent[protocol.MXW01_CMD_INTENSITY] == bytes([heat])
