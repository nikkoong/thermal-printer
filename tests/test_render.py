from __future__ import annotations

import pytest
from PIL import Image

from thermal.render import PrintRequest, TextStyle, render


@pytest.mark.parametrize(
    ("style", "message"),
    [
        ("note", "# Build complete\n\nThe build is **green**.\n\n- tests pass\n- docs updated"),
        ("receipt", "feature work        1\ntests               12\nbugs introduced      0"),
        ("quote", "Small steps, shipped consistently, beat big plans."),
        ("task", "[x] review the diff\n[ ] fix the flaky test\n[ ] take a walk"),
        ("sticker", "SHIP\nIT"),
    ],
)
def test_styles_render_384px(style: str, message: str) -> None:
    job = render(PrintRequest(message=message, title="TEST", style=style))  # type: ignore[arg-type]
    assert job.width == 384
    assert job.height > 0
    assert job.image.mode == "1"
    assert len(job.image.tobytes()) == 48 * job.height


def test_qr_and_image() -> None:
    photo = Image.new("RGB", (200, 100), "white")
    job = render(
        PrintRequest(
            message="Scan this",
            title="QR",
            qr="https://example.com/some/path",
            image=photo,
        )
    )
    assert job.has_qr
    assert job.has_image
    assert job.width == 384
    assert job.height > 100


def test_photo_mode_keeps_grayscale() -> None:
    gradient = Image.linear_gradient("L").resize((160, 120))
    photo = render(PrintRequest(message="", image=gradient, photo_mode=True))
    assert photo.image.mode == "L"
    levels = set(photo.image.tobytes())
    assert 8 < len(levels) <= 16

    mono = render(PrintRequest(message="", image=gradient, photo_mode=False))
    assert mono.image.mode == "1"


def test_empty_request_raises() -> None:
    with pytest.raises(ValueError):
        render(PrintRequest(message="   "))


def test_footer_can_be_hidden() -> None:
    with_footer = render(PrintRequest(message="hello", footer="custom"))
    without_footer = render(PrintRequest(message="hello", footer=""))
    assert without_footer.height < with_footer.height


def test_auto_footer_can_be_hidden() -> None:
    with_stamp = render(PrintRequest(message="hello"))
    without_stamp = render(PrintRequest(message="hello", auto_footer=False))
    assert without_stamp.height < with_stamp.height

    custom_with_stamp = render(PrintRequest(message="hello", footer="custom"))
    custom_without_stamp = render(
        PrintRequest(message="hello", footer="custom", auto_footer=False)
    )
    assert custom_without_stamp.height < custom_with_stamp.height


def test_markdown_links_and_unicode() -> None:
    job = render(
        PrintRequest(
            message="A [link](https://example.com) and `code` and *italic* and 日本語.",
            title="Unicode",
        )
    )
    assert job.width == 384
    assert job.height > 0


def test_words_share_a_baseline() -> None:
    """Words without ascenders ("aaa") must sit as low as words with them ("haa")."""
    job = render(PrintRequest(message="aaa haa", footer=""))
    pixels = job.image.load()

    rows = range(10, 45)
    ink_columns = [any(pixels[x, y] == 0 for y in rows) for x in range(job.width)]

    groups: list[tuple[int, int]] = []
    for x, has_ink in enumerate(ink_columns):
        if not has_ink:
            continue
        # Merge columns that belong to the same word; a real space is wider.
        if groups and x - groups[-1][1] <= 3:
            groups[-1] = (groups[-1][0], x + 1)
        else:
            groups.append((x, x + 1))

    assert len(groups) == 2, "expected two separate words"
    bottoms = [
        max(y for y in rows for x in range(x0, x1) if pixels[x, y] == 0) for x0, x1 in groups
    ]
    assert bottoms[0] == bottoms[1]


def test_text_style_scales_and_decorates() -> None:
    small = render(PrintRequest(message="Hello underline", footer="", text=TextStyle(size=12)))
    large = render(
        PrintRequest(
            message="Hello underline",
            footer="",
            text=TextStyle(size=28, weight=700, underline=True, letter_spacing=2),
        )
    )
    assert large.height > small.height
    assert large.image.tobytes().count(0) > small.image.tobytes().count(0)


def test_vertical_orientation_stays_print_width() -> None:
    job = render(PrintRequest(message="hello", orientation="vertical", footer=""))
    assert job.width == 384
    assert job.height > 0


def test_drawings_and_min_height() -> None:
    shapes = [
        {"tool": "rect", "points": [[0.1, 0.2], [0.5, 0.5]], "stroke_width": 3, "fill": True},
        {"tool": "arrow", "points": [[0.2, 0.3], [0.8, 1.2]], "stroke_width": 2},
        {"tool": "text", "points": [[0.1, 0.1]], "text": "hi", "font_size": 20},
    ]
    job = render(PrintRequest(message="hi", drawings=shapes))
    assert job.width == 384
    assert job.height > 384  # the arrow extends below the text

    blank = render(PrintRequest(message="", min_height=700))
    assert blank.height >= 700


def test_empty_request_without_drawings_still_raises() -> None:
    with pytest.raises(ValueError):
        render(PrintRequest(message="", min_height=0))


def test_empty_checkboxes_and_bullets_each_get_a_line() -> None:
    for line in ("[ ] ", "- "):
        one = render(PrintRequest(message=line, auto_footer=False)).height
        three = render(PrintRequest(message="\n".join([line] * 3), auto_footer=False)).height
        assert three - one > 40
