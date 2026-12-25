from __future__ import annotations

import base64
import io
import math
import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal

import qrcode
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from .darkness import DEFAULT_DARKNESS, clamp_darkness, level

Style = Literal["note", "receipt", "quote", "sticker", "task"]

STYLES: tuple[Style, ...] = ("note", "receipt", "quote", "sticker", "task")

# A few symbols that commonly appear in agent-written messages and that some
# bitmap fonts do not have.  Replacing them keeps the output predictable.
SYMBOL_MAP = {
    "✅": "[x]",
    "✔": "[x]",
    "☑": "[x]",
    "❌": "[ ]",
    "✗": "[ ]",
    "⚠": "!",
    "→": "->",
    "←": "<-",
    "↔": "<->",
    "•": "-",
    "…": "...",
    "—": "-",
    "–": "-",
    "−": "-",
    "×": "x",
    "✓": "[x]",
}


@dataclass
class TextStyle:
    """Document-wide typography, applied on top of each layout's defaults."""

    family: str | None = None
    size: int = 16
    weight: int = 400
    italic: bool = False
    underline: bool = False
    uppercase: bool = False
    letter_spacing: float = 0.0
    line_spacing: float = 1.0
    align: Literal["left", "center", "right"] = "left"


@dataclass
class PrintRequest:
    message: str = ""
    title: str | None = None
    style: Style = "note"
    footer: str | None = None
    qr: str | None = None
    image: Image.Image | None = None
    invert_image: bool = False
    width_px: int = 384
    darkness: int = DEFAULT_DARKNESS  # 1..5
    feed_dots: int = 80
    label_mode: bool = False
    source: str | None = None
    auto_footer: bool = True
    photo_mode: bool = True
    orientation: Literal["horizontal", "vertical"] = "horizontal"
    text: TextStyle = field(default_factory=TextStyle)
    drawings: list[dict[str, object]] = field(default_factory=list)
    min_height: int = 0


@dataclass
class RenderedJob:
    image: Image.Image
    style: str
    title: str
    width: int
    height: int
    created_at: str
    has_image: bool = False
    has_qr: bool = False
    meta: dict[str, object] = field(default_factory=dict)

    def png_bytes(self) -> bytes:
        out = io.BytesIO()
        self.image.save(out, format="PNG", optimize=True)
        return out.getvalue()

    def save_png(self, path: Path | str) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        self.image.save(target, format="PNG", optimize=True)
        return target


# ---------------------------------------------------------------------------
# Fonts


_FONT_CANDIDATES: dict[str, list[str]] = {
    "sans": [
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/System/Library/Fonts/SFNS.ttf",
        "/Library/Fonts/Arial.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ],
    "sans_bold": [
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial Black.ttf",
        "/System/Library/Fonts/HelveticaNeue.ttc",
        "C:/Windows/Fonts/arialbd.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ],
    "sans_italic": [
        "/System/Library/Fonts/Supplemental/Arial Italic.ttf",
        "C:/Windows/Fonts/ariali.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Italic.ttf",
    ],
    "sans_bolditalic": [
        "/System/Library/Fonts/Supplemental/Arial Bold Italic.ttf",
        "C:/Windows/Fonts/arialbi.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-BoldOblique.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-BoldItalic.ttf",
    ],
    "mono": [
        "/System/Library/Fonts/SFNSMono.ttf",
        "/System/Library/Fonts/Menlo.ttc",
        "/System/Library/Fonts/Supplemental/Courier New.ttf",
        "C:/Windows/Fonts/consola.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
    ],
    "mono_bold": [
        "/System/Library/Fonts/Supplemental/Courier New Bold.ttf",
        "C:/Windows/Fonts/consolab.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Bold.ttf",
    ],
    "mono_italic": [
        "/System/Library/Fonts/Supplemental/Courier New Italic.ttf",
        "C:/Windows/Fonts/consolai.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Oblique.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Italic.ttf",
    ],
    "mono_bolditalic": [
        "/System/Library/Fonts/Supplemental/Courier New Bold Italic.ttf",
        "C:/Windows/Fonts/consolaz.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-BoldOblique.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-BoldItalic.ttf",
    ],
    "serif": [
        "/System/Library/Fonts/Supplemental/Georgia.ttf",
        "/System/Library/Fonts/Supplemental/Times New Roman.ttf",
        "C:/Windows/Fonts/georgia.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf",
    ],
    "serif_bold": [
        "/System/Library/Fonts/Supplemental/Georgia Bold.ttf",
        "/System/Library/Fonts/Supplemental/Times New Roman Bold.ttf",
        "C:/Windows/Fonts/georgiab.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf",
    ],
    "serif_italic": [
        "/System/Library/Fonts/Supplemental/Georgia Italic.ttf",
        "/System/Library/Fonts/Supplemental/Times New Roman Italic.ttf",
        "C:/Windows/Fonts/georgiai.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Italic.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSerif-Italic.ttf",
    ],
    "serif_bolditalic": [
        "/System/Library/Fonts/Supplemental/Georgia Bold Italic.ttf",
        "/System/Library/Fonts/Supplemental/Times New Roman Bold Italic.ttf",
        "C:/Windows/Fonts/georgiaz.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif-BoldItalic.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSerif-BoldItalic.ttf",
    ],
}

_ROLE_FALLBACK = {
    "sans": "sans",
    "sans_bold": "sans",
    "sans_italic": "sans",
    "sans_bolditalic": "sans_bold",
    "mono": "sans",
    "mono_bold": "mono",
    "mono_italic": "mono",
    "mono_bolditalic": "mono_bold",
    "serif": "sans",
    "serif_bold": "sans_bold",
    "serif_italic": "sans_italic",
    "serif_bolditalic": "serif_bold",
}


def _first_existing(paths: Iterable[str]) -> str | None:
    for path in paths:
        if Path(path).exists():
            return path
    return None


@dataclass(frozen=True)
class _ResolvedFont:
    font: ImageFont.ImageFont
    weight: int
    italic: bool
    path: str | None = None


def _family_key(role: str) -> str:
    if role == "code" or role.startswith("mono"):
        return "mono"
    if role.startswith("serif"):
        return "serif"
    return "sans"


class FontBook:
    def __init__(self, text: TextStyle | None = None) -> None:
        self.text = text or TextStyle()
        self._paths = {role: _first_existing(paths) for role, paths in _FONT_CANDIDATES.items()}
        self._catalog = None
        self._cache: dict[tuple[object, ...], _ResolvedFont] = {}

    @property
    def scale(self) -> float:
        return max(0.6, min(3.0, float(self.text.size) / 16.0))

    def scaled(self, size: float) -> int:
        return max(6, int(round(float(size) * self.scale)))

    def line_step(self, px: float, *, scale: bool = True) -> int:
        factor = self.scale if scale else 1.0
        spacing = max(0.6, min(2.5, float(self.text.line_spacing)))
        return max(1, int(round(float(px) * factor * spacing)))

    def _get_catalog(self):
        if self._catalog is None:
            from .fonts import get_catalog

            self._catalog = get_catalog()
        return self._catalog

    def _default_key(self, family: str, weight: int, italic: bool) -> str:
        if italic and weight >= 600:
            key = f"{family}_bolditalic"
            if key in self._paths:
                return key
            key = f"{family}_bold" if f"{family}_bold" in self._paths else f"{family}_italic"
            return key
        if italic:
            key = f"{family}_italic"
            return key if key in self._paths else family
        if weight >= 600:
            return f"{family}_bold" if f"{family}_bold" in self._paths else family
        return family

    def resolve(
        self,
        role: str,
        size: float,
        *,
        weight: int | None = None,
        italic: bool | None = None,
        scale: bool = True,
        force_mono: bool = False,
    ) -> _ResolvedFont:
        role_weight = 700 if "bold" in role else 400
        role_italic = "italic" in role
        desired_weight = max(100, min(950, int(weight if weight is not None else role_weight)))
        desired_italic = bool(italic if italic is not None else role_italic)
        pixel_size = self.scaled(size) if scale else max(6, int(round(size)))
        family = _family_key(role)
        custom = None if (force_mono or role == "code") else (self.text.family or None)

        key = (role, pixel_size, desired_weight, desired_italic, scale, family, custom)
        cached = self._cache.get(key)
        if cached is not None:
            return cached

        path: str | None = None
        index = 0
        actual_weight = 400
        actual_italic = desired_italic
        if custom:
            variant = self._get_catalog().match(custom, desired_weight, desired_italic)
            if variant is not None:
                path = variant.path
                index = variant.index
                actual_weight = variant.weight
                actual_italic = variant.italic

        if not path:
            fallback_key = self._default_key(family, desired_weight, desired_italic)
            path = self._paths.get(fallback_key) or self._paths.get(
                _ROLE_FALLBACK.get(fallback_key, "sans")
            )
            actual_weight = 700 if "bold" in fallback_key else 400
            actual_italic = "italic" in fallback_key
            index = 0

        font: ImageFont.ImageFont | None = None
        if path:
            try:
                font = ImageFont.truetype(path, pixel_size, index=index)
            except (OSError, ValueError):
                font = None
        if font is None:
            try:
                font = ImageFont.load_default(size=pixel_size)
            except TypeError:  # Pillow < 10.1
                font = ImageFont.load_default()
            actual_weight = 400

        resolved = _ResolvedFont(
            font=font, weight=actual_weight, italic=actual_italic, path=path
        )
        self._cache[key] = resolved
        return resolved

    def get(
        self,
        role: str,
        size: float,
        *,
        weight: int | None = None,
        italic: bool | None = None,
        scale: bool = True,
        force_mono: bool = False,
    ) -> ImageFont.ImageFont:
        return self.resolve(
            role,
            size,
            weight=weight,
            italic=italic,
            scale=scale,
            force_mono=force_mono,
        ).font


# ---------------------------------------------------------------------------
# Lightweight markdown


_TOKEN_RE = re.compile(
    r"(\*\*.+?\*\*|__.+?__|`[^`\n]+`|\+\+.+?\+\+|~~.+?~~|\*[^*\n]+?\*|_[^_\n]+?_)",
    re.DOTALL,
)


def sanitize_text(text: str) -> str:
    text = unicodedata.normalize("NFC", text or "")
    for old, new in SYMBOL_MAP.items():
        text = text.replace(old, new)
    return text.replace("\t", "    ").replace("\r\n", "\n").replace("\r", "\n")


def strip_inline_markup(text: str) -> str:
    """Remove markdown that cannot be represented by a single font run."""
    text = re.sub(r"<u>(.+?)</u>", r"++\1++", text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"<ins>(.+?)</ins>", r"++\1++", text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"<((?:https?|mailto):[^>]+)>", r"\1", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\\([\\`*_{}\[\]()#+\-.!])", r"\1", text)
    return text


def parse_inline(text: str) -> list[tuple[str, str]]:
    """Split a paragraph into (text, style) segments."""
    text = strip_inline_markup(text)
    out: list[tuple[str, str]] = []
    pos = 0
    for match in _TOKEN_RE.finditer(text):
        if match.start() > pos:
            out.append((text[pos : match.start()], "regular"))
        token = match.group(0)
        if token.startswith("**") or token.startswith("__"):
            out.append((token[2:-2], "bold"))
        elif token.startswith("`"):
            out.append((token[1:-1], "code"))
        elif token.startswith("++"):
            out.append((token[2:-2], "underline"))
        elif token.startswith("~~"):
            out.append((token[2:-2], "strike"))
        else:
            out.append((token[1:-1], "italic"))
        pos = match.end()
    if pos < len(text):
        out.append((text[pos:], "regular"))
    if not out:
        out.append(("", "regular"))
    # Merge adjacent segments with the same style.
    merged: list[tuple[str, str]] = []
    for segment, style in out:
        if merged and merged[-1][1] == style:
            merged[-1] = (merged[-1][0] + segment, style)
        else:
            merged.append((segment, style))
    return merged


@dataclass
class _Run:
    text: str
    font: ImageFont.ImageFont
    underline: bool = False
    strike: bool = False
    letter_spacing: float = 0.0
    fake_bold: bool = False


def _measure(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont) -> float:
    if not text:
        return 0.0
    try:
        return float(draw.textlength(text, font=font))
    except Exception:
        return float(len(text) * max(1, getattr(font, "size", 8)) * 0.55)


def _measure_run(draw: ImageDraw.ImageDraw, run: _Run) -> float:
    if not run.text:
        return 0.0
    if run.letter_spacing:
        try:
            return sum(_measure(draw, char, run.font) for char in run.text) + (
                run.letter_spacing * max(0, len(run.text) - 1)
            )
        except Exception:
            pass
    return _measure(draw, run.text, run.font)


def _ink_spread(font: ImageFont.ImageFont, ink: float) -> float:
    """Extra outline, in dots, that makes thin strokes print as solid lines.

    Proportional to the text size so small letters keep their holes and dots, and halved for
    bold faces, which are already wide enough to print solidly.
    """
    spread = min(1.0, getattr(font, "size", 10) * ink)
    try:
        style = (font.getname()[1] or "").lower()
    except (AttributeError, OSError):
        style = ""
    return spread / 2 if any(name in style for name in ("bold", "heavy", "black")) else spread


def _ascent(font: ImageFont.ImageFont) -> int:
    """Font-constant ascent, so words do not shift based on their glyphs."""
    try:
        ascent, _descent = font.getmetrics()
        return int(ascent)
    except Exception:
        return int(max(1, getattr(font, "size", 8)) * 0.9)


def _slice_run(run: _Run, text: str) -> _Run:
    return _Run(
        text,
        run.font,
        underline=run.underline,
        strike=run.strike,
        letter_spacing=run.letter_spacing,
        fake_bold=run.fake_bold,
    )


def _runs_for(
    text: str,
    book: FontBook,
    size: int,
    *,
    base: str = "regular",
    heading: bool = False,
) -> list[_Run]:
    styles = parse_inline(text)
    base_role = "sans"
    if base.startswith("serif"):
        base_role = "serif"
    elif base.startswith("mono"):
        base_role = "mono"

    base_weight = max(700, book.text.weight) if heading else book.text.weight
    runs: list[_Run] = []
    for segment, style in styles:
        if not segment:
            continue
        role = base_role
        weight = base_weight
        italic = book.text.italic
        underline = book.text.underline
        strike = False
        spacing = book.text.letter_spacing * book.scale if style != "code" else 0.0
        if style == "code":
            role = "code"
            weight = 400
            italic = False
            spacing = 0.0
        elif style == "bold":
            weight = max(700, base_weight)
        elif style == "bolditalic":
            weight = max(700, base_weight)
            italic = True
        elif style == "italic":
            italic = True
        elif style == "underline":
            underline = True
        elif style == "strike":
            strike = True

        if book.text.uppercase and style != "code":
            segment = segment.upper()

        resolved = book.resolve(role, size, weight=weight, italic=italic)
        runs.append(
            _Run(
                segment,
                resolved.font,
                underline=underline,
                strike=strike,
                letter_spacing=spacing,
                fake_bold=(weight - resolved.weight) >= 150 and weight >= 600,
            )
        )
    return runs


def _layout_runs(
    draw: ImageDraw.ImageDraw,
    runs: Sequence[_Run],
    max_width: float,
) -> list[list[_Run]]:
    """Greedy word wrap that preserves per-word fonts."""
    lines: list[list[_Run]] = []
    line: list[_Run] = []
    width = 0.0
    need_space = False

    def flush() -> None:
        nonlocal line, width, need_space
        if line:
            lines.append(line)
        line = []
        width = 0.0
        need_space = False

    for run in runs:
        for token in re.findall(r"\s+|\S+", run.text):
            if token.isspace():
                need_space = True
                continue

            word = _slice_run(run, token)
            word_w = _measure_run(draw, word)
            space = _slice_run(run, " ")
            space_w = _measure_run(draw, space) if (line and need_space) else 0.0

            if word_w <= max_width and width + space_w + word_w <= max_width:
                if space_w:
                    line.append(space)
                    width += space_w
                line.append(word)
                width += word_w
                need_space = False
                continue

            if line:
                flush()
                space_w = 0.0

            if word_w <= max_width:
                line.append(word)
                width = word_w
                need_space = False
                continue

            # Extremely long token: break it by character.
            for char in token:
                piece = _slice_run(run, char)
                char_w = _measure_run(draw, piece)
                if line and width + char_w > max_width:
                    flush()
                line.append(piece)
                width += char_w
            need_space = False

    flush()
    return lines


class Canvas:
    def __init__(
        self,
        width: int = 384,
        margin: int = 18,
        max_height: int = 8000,
        book: FontBook | None = None,
        photo_mode: bool = False,
        darkness: int = DEFAULT_DARKNESS,
    ) -> None:
        self.width = width
        self.margin = margin
        self.max_height = max_height
        self.book = book or FontBook()
        self.photo_mode = photo_mode
        self.darkness = level(darkness)
        self.photo_boxes: list[tuple[int, int, int, int]] = []
        self.image = Image.new("L", (width, min(max_height, 2400)), 255)
        self.draw = ImageDraw.Draw(self.image)
        self.y = margin

    @property
    def right(self) -> int:
        return self.width - self.margin

    @property
    def content_width(self) -> int:
        return self.width - 2 * self.margin

    def _ensure(self, extra: int) -> None:
        needed = self.y + max(0, extra) + self.margin
        if needed <= self.image.height:
            return
        new_height = min(self.max_height, max(needed + 400, int(self.image.height * 1.35)))
        if new_height <= self.image.height:
            return
        new_image = Image.new("L", (self.width, new_height), 255)
        new_image.paste(self.image, (0, 0))
        self.image = new_image
        self.draw = ImageDraw.Draw(new_image)

    def gap(self, px: int) -> None:
        self.y += max(0, int(px))

    def rule(self, *, x0: int | None = None, x1: int | None = None, width: int = 1) -> None:
        width = max(width, self.darkness.line_width)
        x0 = self.margin if x0 is None else x0
        x1 = self.right if x1 is None else x1
        self._ensure(width + 2)
        self.draw.line((x0, self.y, x1, self.y), fill=0, width=max(1, width))
        self.y += max(1, width)

    def dashed_rule(self, *, x0: int | None = None, x1: int | None = None, dash: int = 4, gap: int = 3) -> None:
        x0 = self.margin if x0 is None else x0
        x1 = self.right if x1 is None else x1
        self._ensure(2)
        x = x0
        while x < x1:
            self.draw.line(
                (x, self.y, min(x + dash, x1), self.y), fill=0, width=self.darkness.line_width
            )
            x += dash + gap
        self.y += self.darkness.line_width

    def text(
        self,
        x: int,
        text: str,
        font: ImageFont.ImageFont,
        *,
        fill: int = 0,
        anchor: str = "la",
        baseline: int | None = None,
        letter_spacing: float = 0.0,
        stroke_width: float = 0,
    ) -> None:
        if not text:
            return
        stroke_width += _ink_spread(font, self.darkness.ink)
        self._ensure(int(getattr(font, "size", 10) * 1.8))
        y = self.y if baseline is None else baseline
        if letter_spacing:
            cursor = x
            characters = list(text)
            for index, char in enumerate(characters):
                try:
                    self.draw.text(
                        (cursor, y),
                        char,
                        font=font,
                        fill=fill,
                        anchor=anchor,
                        stroke_width=stroke_width,
                        stroke_fill=fill,
                    )
                except (ValueError, TypeError):
                    self.draw.text((cursor, y), char, font=font, fill=fill)
                cursor += _measure(self.draw, char, font)
                if index < len(characters) - 1:
                    cursor += letter_spacing
            return
        try:
            self.draw.text(
                (x, y),
                text,
                font=font,
                fill=fill,
                anchor=anchor,
                stroke_width=stroke_width,
                stroke_fill=fill,
            )
        except (ValueError, TypeError):
            self.draw.text((x, y), text, font=font, fill=fill)

    def paste(self, image: Image.Image, x: int | None = None) -> None:
        x = self.margin if x is None else x
        self._ensure(image.height + 2)
        self.image.paste(image.convert("L"), (x, self.y))
        self.y += image.height

    def crop(self) -> Image.Image:
        bottom = min(self.image.height, max(self.y + self.margin, self.margin * 2))
        return self.image.crop((0, 0, self.width, bottom))

    def photo_mask(self, height: int) -> Image.Image:
        """0 where a continuous-tone photo sits, 255 everywhere else."""
        mask = Image.new("L", (self.width, height), 255)
        for box in self.photo_boxes:
            mask.paste(0, box)
        return mask


def _draw_runs(
    canvas: Canvas,
    runs: Sequence[_Run],
    *,
    x: int | None = None,
    max_width: int | None = None,
    line_height: int,
    center: bool = False,
    space_after: int = 0,
) -> None:
    book = canvas.book
    x = canvas.margin if x is None else x
    max_width = (canvas.right - x) if max_width is None else max_width
    align = "center" if center else book.text.align
    lines = _layout_runs(canvas.draw, runs, max_width)
    underline_width = max(1, int(round(1.2 * book.scale)))
    stroke_width = max(1, int(round(book.scale)))
    for line in lines:
        while line and line[-1].text.isspace():
            line.pop()
        if not line:
            continue
        total = sum(_measure_run(canvas.draw, run) for run in line)
        if align == "center":
            cursor = x + max(0, int((max_width - total) / 2))
        elif align == "right":
            cursor = x + max(0, int(max_width - total))
        else:
            cursor = x
        # Draw every run on one shared baseline.  Anchoring each word by its
        # own glyph bounds makes words without ascenders sit higher than their
        # neighbours.
        baseline = canvas.y + max(_ascent(run.font) for run in line)
        for run in line:
            run_width = _measure_run(canvas.draw, run)
            canvas.text(
                cursor,
                run.text,
                run.font,
                anchor="ls",
                baseline=baseline,
                letter_spacing=run.letter_spacing,
                stroke_width=stroke_width if run.fake_bold else 0,
            )
            if run.underline:
                canvas.draw.line(
                    (cursor, baseline + max(2, int(round(2 * book.scale))),
                     cursor + run_width, baseline + max(2, int(round(2 * book.scale)))),
                    fill=0,
                    width=underline_width,
                )
            if run.strike:
                strike_y = baseline - max(2, int(round(_ascent(run.font) * 0.32)))
                canvas.draw.line(
                    (cursor, strike_y, cursor + run_width, strike_y),
                    fill=0,
                    width=underline_width,
                )
            cursor += run_width
        canvas.y += book.line_step(line_height)
    canvas.y += int(round(space_after * book.scale))


def _wrap_plain(
    draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int
) -> list[str]:
    words = text.split()
    if not words:
        return [""]
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if not current or _measure(draw, candidate, font) <= max_width:
            current = candidate
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    # Split words that are wider than the line.
    out: list[str] = []
    for line in lines:
        if _measure(draw, line, font) <= max_width:
            out.append(line)
            continue
        piece = ""
        for char in line:
            if piece and _measure(draw, piece + char, font) > max_width:
                out.append(piece)
                piece = char
            else:
                piece += char
        if piece:
            out.append(piece)
    return out or [""]


# ---------------------------------------------------------------------------
# Blocks


def _is_rule(line: str) -> bool:
    stripped = line.strip()
    return len(stripped) >= 3 and len(set(stripped)) == 1 and stripped[0] in "-*_"


def _parse_blocks(message: str, *, preserve_lines: bool = False) -> list[tuple[str, object]]:
    lines = message.split("\n")
    blocks: list[tuple[str, object]] = []
    paragraph: list[str] = []
    code: list[str] = []
    in_code = False

    def emit_paragraph() -> None:
        nonlocal paragraph
        if paragraph:
            blocks.append(("paragraph", "\n".join(paragraph)))
            paragraph = []

    for raw in lines:
        line = raw.rstrip()
        stripped = line.strip()

        if stripped.startswith("```"):
            emit_paragraph()
            if in_code:
                blocks.append(("code", "\n".join(code)))
                code = []
                in_code = False
            else:
                in_code = True
            continue

        if in_code:
            code.append(raw)
            continue

        if not stripped:
            emit_paragraph()
            blocks.append(("blank", None))
            continue

        if _is_rule(line) or stripped in {"***", "---"}:
            emit_paragraph()
            blocks.append(("rule", None))
            continue

        heading = re.match(r"^(#{1,3})\s+(.*)$", stripped)
        if heading:
            emit_paragraph()
            blocks.append(("heading", (len(heading.group(1)), heading.group(2))))
            continue

        quote = re.match(r"^>\s?(.*)$", stripped)
        if quote:
            emit_paragraph()
            blocks.append(("quote", quote.group(1)))
            continue

        task = re.match(r"^(?:[-*+]\s+)?\[([ xX])\](?:\s+(.*))?$", stripped)
        if task:
            emit_paragraph()
            blocks.append(("task", (task.group(1).lower() == "x", task.group(2) or "")))
            continue

        bullet = re.match(r"^[-*+](?:\s+(.*))?$", stripped)
        if bullet:
            emit_paragraph()
            blocks.append(("bullet", bullet.group(1) or ""))
            continue

        numbered = re.match(r"^(\d+)[.)]\s+(.*)$", stripped)
        if numbered:
            emit_paragraph()
            blocks.append(("numbered", (numbered.group(1), numbered.group(2))))
            continue

        if preserve_lines:
            emit_paragraph()
            blocks.append(("line", line))
        else:
            if paragraph and line.endswith("  "):
                emit_paragraph()
            paragraph.append(stripped)

    emit_paragraph()
    if in_code and code:
        blocks.append(("code", "\n".join(code)))
    return blocks


def _draw_heading(canvas: Canvas, level: int, text: str, book: FontBook) -> None:
    size = {1: 27, 2: 22, 3: 18}.get(level, 18)
    line_height = {1: 32, 2: 27, 3: 23}.get(level, 23)
    canvas.gap(5 if canvas.y > canvas.margin else 0)
    _draw_runs(
        canvas,
        _runs_for(text, book, size, heading=True),
        line_height=line_height,
        space_after=4,
    )
    if level == 1:
        canvas.rule(width=2)
        canvas.gap(5)
    else:
        canvas.gap(2)


# An empty item still gets a line, with room to write on it by hand.
_BLANK_ITEM_HEIGHT = 28


def _draw_bullet(canvas: Canvas, text: str, book: FontBook, number: str | None = None) -> None:
    marker = f"{number}." if number else "-"
    font = book.get("sans", 16)
    canvas.text(canvas.margin, marker, font)
    if not text:
        canvas.gap(int(_BLANK_ITEM_HEIGHT * book.scale))
        return
    offset = int(round(18 * book.scale))
    _draw_runs(
        canvas,
        _runs_for(text, book, 16),
        x=canvas.margin + offset,
        max_width=canvas.content_width - offset,
        line_height=22,
        space_after=3,
    )


def _draw_task_item(canvas: Canvas, checked: bool, text: str, book: FontBook, size: int = 16) -> None:
    box = max(8, int(round(12 * book.scale)))
    top = canvas.y + max(2, int(round(4 * book.scale)))
    canvas._ensure(box + 6)
    canvas.draw.rectangle(
        (canvas.margin, top, canvas.margin + box, top + box),
        outline=0,
        width=canvas.darkness.line_width,
    )
    if checked:
        stroke = max(1, int(round(2 * book.scale)))
        canvas.draw.line(
            (canvas.margin + box * 0.17, top + box * 0.5,
             canvas.margin + box * 0.42, top + box * 0.83),
            fill=0,
            width=stroke,
        )
        canvas.draw.line(
            (canvas.margin + box * 0.42, top + box * 0.83,
             canvas.margin + box * 0.85, top + box * 0.17),
            fill=0,
            width=stroke,
        )
    if not text:
        canvas.gap(int(_BLANK_ITEM_HEIGHT * book.scale))
        return
    offset = max(14, int(round(20 * book.scale)))
    _draw_runs(
        canvas,
        _runs_for(text, book, size),
        x=canvas.margin + offset,
        max_width=canvas.content_width - offset,
        line_height=size + 8,
        space_after=5,
    )


def _draw_quote(canvas: Canvas, text: str, book: FontBook, size: int = 16) -> None:
    bar_x = canvas.margin
    start_y = canvas.y
    _draw_runs(
        canvas,
        _runs_for(text, book, size, base="serif"),
        x=canvas.margin + 12,
        max_width=canvas.content_width - 12,
        line_height=size + 7,
        space_after=4,
    )
    canvas.draw.line((bar_x, start_y, bar_x, max(start_y, canvas.y - 1)), fill=0, width=2)


def _draw_code(canvas: Canvas, text: str, book: FontBook) -> None:
    canvas.gap(3)
    canvas.dashed_rule()
    canvas.gap(5)
    font = book.get("code", 13)
    for line in text.split("\n"):
        wrapped = _wrap_plain(canvas.draw, line, font, canvas.content_width - 8) if line else [""]
        for piece in wrapped:
            canvas.text(canvas.margin + 8, piece, font)
            canvas.y += book.line_step(17)
    canvas.gap(4)
    canvas.dashed_rule()
    canvas.gap(6)


def _draw_qr(canvas: Canvas, data: str, book: FontBook) -> None:
    data = data.strip()
    if not data:
        return
    if len(data) > 900:
        raise ValueError("QR data is too long (maximum 900 characters)")
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=4,
        border=2,
    )
    qr.add_data(data)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white").convert("L")
    max_side = min(190, canvas.content_width)
    if img.width > max_side or img.height > max_side:
        # Nearest-neighbour keeps QR modules crisp.
        ratio = max_side / max(img.width, img.height)
        img = img.resize(
            (max(1, int(img.width * ratio)), max(1, int(img.height * ratio))),
            Image.Resampling.NEAREST,
        )
    canvas.gap(8)
    x = (canvas.width - img.width) // 2
    canvas.paste(img, x)
    if data.upper().startswith("WIFI:"):
        canvas.gap(4)
        return  # The raw join code means nothing to a reader.
    caption_font = book.get("code", 9)
    for line in _wrap_plain(canvas.draw, data, caption_font, canvas.content_width)[:2]:
        w = _measure(canvas.draw, line, caption_font)
        canvas.text(int((canvas.width - w) / 2), line, caption_font)
        canvas.y += book.line_step(11)
    canvas.gap(4)


def _draw_image(canvas: Canvas, image: Image.Image, *, invert: bool = False) -> None:
    prepared = prepare_image(
        image,
        canvas.content_width,
        invert=invert,
        photo=canvas.photo_mode,
        gamma=canvas.darkness.gamma,
    )
    canvas.gap(8)
    x, top = (canvas.width - prepared.width) // 2, canvas.y
    canvas.paste(prepared, x)
    canvas.photo_boxes.append((x, top, x + prepared.width, top + prepared.height))
    canvas.gap(4)


def _draw_footer(canvas: Canvas, request: PrintRequest, book: FontBook, *, compact: bool = False) -> None:
    if request.footer == "":
        return
    custom = (request.footer or "").strip()
    show_stamp = bool(request.auto_footer)
    if not custom and (compact or not show_stamp):
        return
    canvas.gap(7)
    canvas.dashed_rule()
    canvas.gap(4)
    small = book.get("sans", 9, weight=book.text.weight, italic=book.text.italic)
    if custom:
        for line in custom.split("\n"):
            for wrapped in _wrap_plain(canvas.draw, line, small, canvas.content_width):
                canvas.text(canvas.margin, wrapped, small)
                canvas.y += book.line_step(11)
    if show_stamp:
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        source = f" via {request.source}" if request.source else ""
        footer_line = f"{stamp}{source}"
        if book.text.uppercase:
            footer_line = footer_line.upper()
        w = _measure(canvas.draw, footer_line, small)
        canvas.text(canvas.right - int(w), footer_line, small)
        canvas.y += book.line_step(11)


# ---------------------------------------------------------------------------
# Renderers


def _render_note(canvas: Canvas, request: PrintRequest, book: FontBook, blocks: list[tuple[str, object]]) -> None:
    if request.title:
        _draw_runs(
            canvas,
            _runs_for(request.title, book, 26, heading=True),
            line_height=31,
            space_after=2,
        )
        canvas.rule(width=2)
        canvas.gap(7)
    for kind, value in blocks:
        if kind == "blank":
            canvas.gap(4)
        elif kind == "heading":
            level, text = value  # type: ignore[misc]
            _draw_heading(canvas, int(level), str(text), book)
        elif kind == "rule":
            canvas.gap(5)
            canvas.dashed_rule()
            canvas.gap(7)
        elif kind == "paragraph":
            _draw_runs(
                canvas,
                _runs_for(str(value), book, 16),
                line_height=22,
                space_after=5,
            )
        elif kind == "line":
            _draw_runs(canvas, _runs_for(str(value), book, 16), line_height=22, space_after=3)
        elif kind == "bullet":
            _draw_bullet(canvas, str(value), book)
        elif kind == "numbered":
            number, text = value  # type: ignore[misc]
            _draw_bullet(canvas, str(text), book, number=str(number))
        elif kind == "task":
            checked, text = value  # type: ignore[misc]
            _draw_task_item(canvas, bool(checked), str(text), book)
        elif kind == "quote":
            _draw_quote(canvas, str(value), book)
        elif kind == "code":
            _draw_code(canvas, str(value), book)

    if request.image is not None:
        _draw_image(canvas, request.image, invert=request.invert_image)
    if request.qr:
        _draw_qr(canvas, request.qr, book)
    _draw_footer(canvas, request, book)


def _render_receipt(canvas: Canvas, request: PrintRequest, book: FontBook, blocks: list[tuple[str, object]]) -> None:
    title = (request.title or "RECEIPT").upper()
    _draw_runs(
        canvas,
        _runs_for(title, book, 20, base="mono", heading=True),
        line_height=24,
        center=True,
        space_after=3,
    )
    canvas.gap(3)
    canvas.dashed_rule()
    canvas.gap(6)

    mono = book.get("mono", 14, weight=book.text.weight, italic=book.text.italic)
    for kind, value in blocks:
        if kind == "blank":
            canvas.gap(5)
        elif kind == "rule":
            canvas.dashed_rule()
            canvas.gap(5)
        elif kind in {"paragraph", "line"}:
            for line in str(value).split("\n"):
                _draw_receipt_line(canvas, line, mono, book)
        elif kind == "heading":
            level, text = value  # type: ignore[misc]
            _draw_runs(
                canvas,
                _runs_for(str(text), book, 17, base="mono", heading=True),
                line_height=21,
                space_after=3,
            )
        elif kind == "bullet":
            _draw_runs(
                canvas,
                _runs_for(f"* {value}", book, 14, base="mono"),
                line_height=19,
                space_after=2,
            )
        elif kind == "numbered":
            number, text = value  # type: ignore[misc]
            _draw_runs(
                canvas,
                _runs_for(f"{number}. {text}", book, 14, base="mono"),
                line_height=19,
                space_after=2,
            )
        elif kind == "task":
            checked, text = value  # type: ignore[misc]
            mark = "[x]" if checked else "[ ]"
            _draw_runs(
                canvas,
                _runs_for(f"{mark} {text}", book, 14, base="mono"),
                line_height=19,
                space_after=2,
            )
        elif kind == "quote":
            _draw_runs(
                canvas,
                _runs_for(f"> {value}", book, 13, base="mono"),
                line_height=18,
                space_after=2,
            )
        elif kind == "code":
            _draw_code(canvas, str(value), book)

    if request.image is not None:
        _draw_image(canvas, request.image, invert=request.invert_image)
    if request.qr:
        _draw_qr(canvas, request.qr, book)
    canvas.gap(4)
    canvas.dashed_rule()
    _draw_footer(canvas, request, book)


def _draw_receipt_line(
    canvas: Canvas, line: str, font: ImageFont.ImageFont, book: FontBook
) -> None:
    """Two-column layout when a line has 2+ spaces between item and amount."""
    match = re.match(r"^(.*?)\s{2,}(\S.*)$", line)
    spacing = book.text.letter_spacing * book.scale

    def width_of(text: str) -> float:
        measured = _measure(canvas.draw, text, font)
        if spacing and len(text) > 1:
            measured += spacing * (len(text) - 1)
        return measured

    if match and width_of(line) <= canvas.content_width:
        left, right = match.group(1), match.group(2)
        if book.text.uppercase:
            left, right = left.upper(), right.upper()
        canvas.text(canvas.margin, left, font, letter_spacing=spacing)
        rw = width_of(right)
        right_x = canvas.right - int(rw)
        canvas.text(right_x, right, font, letter_spacing=spacing)
        if book.text.underline:
            baseline = canvas.y + _ascent(font)
            y = baseline + max(2, int(round(2 * book.scale)))
            width = max(1, int(round(1.2 * book.scale)))
            lw = width_of(left)
            canvas.draw.line((canvas.margin, y, canvas.margin + lw, y), fill=0, width=width)
            canvas.draw.line((right_x, y, right_x + rw, y), fill=0, width=width)
        canvas.y += book.line_step(19)
        return
    _draw_runs(
        canvas,
        _runs_for(line, book, 14, base="mono"),
        line_height=19,
        space_after=2,
    )


def _render_quote(canvas: Canvas, request: PrintRequest, book: FontBook, blocks: list[tuple[str, object]]) -> None:
    canvas.gap(2)
    canvas.rule(width=1)
    canvas.gap(14)
    if request.title:
        _draw_runs(
            canvas,
            _runs_for(request.title.upper(), book, 10, heading=True),
            line_height=14,
            center=True,
            space_after=9,
        )
    quote_mark = book.get("serif", 46)
    canvas.text(canvas.margin, "\u201c", quote_mark, anchor="lt")
    canvas.gap(int(20 * book.scale))

    text_parts: list[str] = []
    for kind, value in blocks:
        if kind in {"paragraph", "line", "quote"} and value:
            text_parts.append(str(value))
        elif kind == "blank":
            text_parts.append("")
        elif kind == "heading":
            _level, text = value  # type: ignore[misc]
            text_parts.append(str(text))
        elif kind == "bullet":
            text_parts.append(f"- {value}")
        elif kind == "task":
            checked, text = value  # type: ignore[misc]
            text_parts.append(f"[{'x' if checked else ' '}] {text}")
        elif kind == "code":
            text_parts.append(str(value))
    quote_text = "\n".join(text_parts).strip()
    _draw_runs(
        canvas,
        _runs_for(quote_text, book, 23, base="serif"),
        line_height=31,
        center=True,
        space_after=10,
    )
    if request.footer:
        _draw_runs(
            canvas,
            _runs_for(request.footer, book, 12, base="serif"),
            line_height=16,
            center=True,
            space_after=6,
        )
    canvas.gap(4)
    canvas.rule(width=1)
    if request.image is not None:
        _draw_image(canvas, request.image, invert=request.invert_image)
    if request.qr:
        _draw_qr(canvas, request.qr, book)


def _render_task(canvas: Canvas, request: PrintRequest, book: FontBook, blocks: list[tuple[str, object]]) -> None:
    title = request.title or "TO DO"
    _draw_runs(
        canvas,
        _runs_for(title, book, 26, heading=True),
        line_height=31,
        space_after=2,
    )
    canvas.rule(width=2)
    stamp = datetime.now().strftime("%a %d %b").upper()
    small = book.get("sans", 9, weight=book.text.weight, italic=book.text.italic)
    w = _measure(canvas.draw, stamp, small)
    canvas.text(canvas.right - int(w), stamp, small)
    canvas.gap(7)

    any_items = False
    for kind, value in blocks:
        if kind == "blank":
            canvas.gap(4)
        elif kind == "task":
            checked, text = value  # type: ignore[misc]
            _draw_task_item(canvas, bool(checked), str(text), book, size=16)
            any_items = True
        elif kind == "bullet":
            _draw_task_item(canvas, False, str(value), book, size=16)
            any_items = True
        elif kind == "numbered":
            _number, text = value  # type: ignore[misc]
            _draw_task_item(canvas, False, str(text), book, size=16)
            any_items = True
        elif kind in {"paragraph", "line"}:
            for line in str(value).split("\n"):
                _draw_task_item(canvas, False, line, book, size=16)
                any_items = True
        elif kind == "heading":
            _level, text = value  # type: ignore[misc]
            _draw_runs(
                canvas,
                _runs_for(str(text), book, 18, heading=True),
                line_height=23,
                space_after=5,
            )
        elif kind == "rule":
            canvas.dashed_rule()
            canvas.gap(5)
        elif kind == "quote":
            _draw_quote(canvas, str(value), book)
        elif kind == "code":
            _draw_code(canvas, str(value), book)

    if not any_items and request.image is None:
        canvas.gap(2)
        _draw_runs(
            canvas,
            _runs_for("Nothing here yet.", book, 14),
            line_height=20,
            space_after=4,
        )
    if request.image is not None:
        _draw_image(canvas, request.image, invert=request.invert_image)
    if request.qr:
        _draw_qr(canvas, request.qr, book)
    _draw_footer(canvas, request, book)


def _render_sticker(canvas: Canvas, request: PrintRequest, book: FontBook, blocks: list[tuple[str, object]]) -> None:
    # Sticker text is all about impact: flatten blocks and auto-fit the largest
    # font size that still fits a small label.
    parts: list[str] = []
    for kind, value in blocks:
        if kind in {"paragraph", "line", "quote"} and value:
            parts.append(str(value))
        elif kind == "heading":
            _level, text = value  # type: ignore[misc]
            parts.append(str(text))
        elif kind == "bullet":
            parts.append(f"- {value}")
        elif kind == "task":
            checked, text = value  # type: ignore[misc]
            parts.append(f"[{'x' if checked else ' '}] {text}")
        elif kind == "numbered":
            number, text = value  # type: ignore[misc]
            parts.append(f"{number}. {text}")
    message = "\n".join(parts).strip()
    if message:
        # Sticker text is auto-fitted as plain text, but it should not print
        # the markdown markers themselves.
        message = "\n".join(
            "".join(segment for segment, _style in parse_inline(line))
            for line in message.split("\n")
        )
    if not message and request.image is None:
        message = request.title or "HELLO"
        request.title = None
    if book.text.uppercase:
        message = message.upper()

    # Border and inner padding.
    border = 8
    inner = 14
    inner_width = canvas.width - 2 * (border + inner)
    max_text_height = 270

    chosen_size = 18
    chosen_lines: list[str] = []
    sticker_weight = max(700, book.text.weight)
    if message:
        for size in range(64, 17, -2):
            font = book.get(
                "sans_bold", size, weight=sticker_weight, italic=book.text.italic, scale=False
            )
            lines: list[str] = []
            for raw_line in message.split("\n"):
                wrapped = _wrap_plain(canvas.draw, raw_line, font, inner_width)
                lines.extend(wrapped)
            height = len(lines) * int(size * 1.16)
            widest = max((_measure(canvas.draw, line, font) for line in lines), default=0)
            if len(lines) <= 5 and height <= max_text_height and widest <= inner_width:
                chosen_size = size
                chosen_lines = lines
                break
        else:
            font = book.get(
                "sans_bold", 18, weight=sticker_weight, italic=book.text.italic, scale=False
            )
            chosen_lines = _wrap_plain(canvas.draw, message, font, inner_width)

    top = border + inner
    if request.title:
        _draw_runs(
            canvas,
            _runs_for(request.title.upper(), book, 10, heading=True),
            x=border + inner,
            max_width=inner_width,
            line_height=14,
            center=True,
            space_after=5,
        )
        top = canvas.y

    if message:
        font = book.get(
            "sans_bold",
            chosen_size,
            weight=sticker_weight,
            italic=book.text.italic,
            scale=False,
        )
        line_height = int(chosen_size * 1.16)
        canvas.y = max(canvas.y, top)
        underline_w = max(1, int(round(chosen_size / 12)))
        for line in chosen_lines:
            w = _measure(canvas.draw, line, font)
            x = int((canvas.width - w) / 2)
            canvas.text(x, line, font)
            if book.text.underline:
                baseline = canvas.y + _ascent(font)
                y = baseline + max(2, int(round(chosen_size * 0.08)))
                canvas.draw.line((x, y, x + w, y), fill=0, width=underline_w)
            canvas.y += line_height
        canvas.gap(2)

    if request.image is not None:
        _draw_image(canvas, request.image, invert=request.invert_image)

    if request.qr:
        _draw_qr(canvas, request.qr, book)

    if request.footer:
        _draw_runs(
            canvas,
            _runs_for(request.footer, book, 9),
            x=border + inner,
            max_width=inner_width,
            line_height=12,
            center=True,
            space_after=2,
        )

    # Draw a rounded border around the finished content.
    bottom = canvas.y + 2
    canvas._ensure(4)
    canvas.draw.rounded_rectangle(
        (border, border, canvas.width - border, bottom),
        radius=12,
        outline=0,
        width=2,
    )
    canvas.y = bottom + border


def prepare_image(
    image: Image.Image,
    width: int,
    *,
    invert: bool = False,
    photo: bool = False,
    gamma: float = 1.0,
) -> Image.Image:
    img = ImageOps.exif_transpose(image)
    if img.mode in {"RGBA", "LA"} or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        background.alpha_composite(rgba)
        img = background
    img = img.convert("L")
    if invert:
        img = ImageOps.invert(img)
    img = ImageOps.autocontrast(img, cutoff=0.5)
    if gamma != 1.0:
        img = img.point([round(255 * (value / 255) ** gamma) for value in range(256)])
    target_w = max(1, width)
    target_h = max(1, int(img.height * target_w / max(1, img.width)))
    if photo:
        # Keep continuous tones for the MXW01's 4bpp grayscale mode.  A small
        # amount of contrast and edge definition helps thermal output, where
        # the middle tones can wash out.
        img = ImageEnhance.Contrast(img).enhance(1.06)
        img = img.filter(ImageFilter.UnsharpMask(radius=1.2, percent=55, threshold=3))
        return img.resize((target_w, target_h), Image.Resampling.LANCZOS)
    img = img.resize((target_w, target_h), Image.Resampling.LANCZOS)
    return img.convert("1", dither=Image.Dither.FLOYDSTEINBERG)


def _fit_width(image: Image.Image, width: int) -> Image.Image:
    if image.width == width:
        return image
    if image.width > width:
        height = max(1, int(round(image.height * width / image.width)))
        return image.resize((width, height), Image.Resampling.LANCZOS)
    padded = Image.new("L", (width, image.height), 255)
    padded.paste(image, ((width - image.width) // 2, 0))
    return padded


def _pad_height(image: Image.Image, height: int) -> Image.Image:
    if height <= image.height:
        return image
    padded = Image.new("L", (image.width, height), 255)
    padded.paste(image, (0, 0))
    return padded


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _shape_points(shape: dict[str, object]) -> list[tuple[float, float]]:
    raw = shape.get("points")
    points: list[tuple[float, float]] = []
    if isinstance(raw, (list, tuple)):
        for item in raw:
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                try:
                    x = _clamp(float(item[0]))
                    y = max(0.0, min(20.0, float(item[1])))
                except (TypeError, ValueError):
                    continue
                points.append((x, y))
    return points


def _shape_stroke(shape: dict[str, object]) -> float:
    try:
        value = float(shape.get("stroke_width", 2.0) or 2.0)
    except (TypeError, ValueError):
        value = 2.0
    return max(0.5, min(24.0, value))


def _shape_font_size(shape: dict[str, object]) -> float:
    try:
        value = float(shape.get("font_size", 16.0) or 16.0)
    except (TypeError, ValueError):
        value = 16.0
    return max(6.0, min(72.0, value))


def _bounds(points: Sequence[tuple[float, float]]) -> tuple[float, float, float, float]:
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    return min(xs), min(ys), max(xs), max(ys)


def _triangle_points(points: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
    if len(points) >= 3:
        return list(points[:3])
    x0, y0, x1, y1 = _bounds(points)
    return [((x0 + x1) / 2, y0), (x1, y1), (x0, y1)]


def _arrow_head(
    start: tuple[float, float],
    end: tuple[float, float],
    *,
    size: float,
) -> list[tuple[float, float]]:
    angle = math.atan2(end[1] - start[1], end[0] - start[0])
    base_x = end[0] - size * math.cos(angle)
    base_y = end[1] - size * math.sin(angle)
    spread = size * 0.48
    perp_x = -math.sin(angle) * spread
    perp_y = math.cos(angle) * spread
    return [end, (base_x + perp_x, base_y + perp_y), (base_x - perp_x, base_y - perp_y)]


def _draw_drawings(
    image: Image.Image,
    shapes: Sequence[dict[str, object]],
    book: FontBook,
) -> Image.Image:
    """Burn vector annotations into the final bitmap.

    Coordinates are stored as ``(x, y)`` where ``x`` is a fraction of the paper
    width and ``y`` is measured in paper widths.  That keeps a stroke pinned to
    the same physical position when the amount of text (and therefore the
    length of the preview) changes.
    """
    if not shapes:
        return image

    unit = image.width / 384.0
    max_y = 0.0
    for shape in shapes:
        points = _shape_points(shape)
        if not points:
            continue
        _x0, _y0, _x1, y1 = _bounds(points)
        extra = 0.0
        if shape.get("tool") == "text":
            extra = _shape_font_size(shape) * 1.6 / 384.0
        max_y = max(max_y, y1 + extra)

    required = int(math.ceil(max_y * image.width + 18 * unit))
    image = _pad_height(image, required)
    draw = ImageDraw.Draw(image)
    width_px = image.width
    for shape in shapes:
        points = _shape_points(shape)
        if not points:
            continue
        tool = str(shape.get("tool") or "pen")
        stroke = max(1, int(round(_shape_stroke(shape) * unit)))
        filled = bool(shape.get("fill"))
        pixels = [(x * width_px, y * width_px) for x, y in points]
        try:
            if tool == "pen":
                if len(pixels) == 1:
                    x, y = pixels[0]
                    r = max(1.5, stroke / 2)
                    draw.ellipse((x - r, y - r, x + r, y + r), fill=0)
                else:
                    draw.line(pixels, fill=0, width=stroke, joint="curve")
            elif tool == "line":
                draw.line((pixels[0], pixels[-1]), fill=0, width=stroke)
            elif tool == "arrow":
                start, end = pixels[0], pixels[-1]
                draw.line((start, end), fill=0, width=stroke)
                head = _arrow_head(
                    start, end, size=max(7 * unit, stroke * 3.2)
                )
                draw.polygon(head, fill=0)
            elif tool in {"rect", "ellipse", "triangle"}:
                x0, y0, x1, y1 = _bounds(pixels)
                box = (x0, y0, x1, y1)
                if tool == "rect":
                    draw.rectangle(box, fill=0 if filled else None, outline=0, width=stroke)
                elif tool == "ellipse":
                    draw.ellipse(box, fill=0 if filled else None, outline=0, width=stroke)
                else:
                    triangle = _triangle_points(pixels)
                    if filled:
                        draw.polygon(triangle, fill=0)
                    else:
                        draw.line(
                            [*triangle, triangle[0]], fill=0, width=stroke, joint="curve"
                        )
            elif tool == "text":
                text = str(shape.get("text") or "").strip()
                if not text:
                    continue
                size = max(6, int(round(_shape_font_size(shape) * unit)))
                font = book.get("sans", size, weight=700, scale=False)
                draw.multiline_text(pixels[0], text, font=font, fill=0, spacing=max(1, stroke))
        except (ValueError, TypeError, OSError):
            continue
    return image


def render(request: PrintRequest) -> RenderedJob:
    style = request.style if request.style in STYLES else "note"
    width = max(128, min(832, int(request.width_px or 384)))
    request.style = style  # type: ignore[assignment]
    request.darkness = clamp_darkness(request.darkness)
    request.message = sanitize_text(request.message)
    if request.title:
        request.title = sanitize_text(request.title).strip()
    if request.footer:
        request.footer = sanitize_text(request.footer).strip()

    text = request.text or TextStyle()
    text.size = max(8, min(48, int(text.size or 16)))
    text.weight = max(100, min(950, int(text.weight or 400)))
    text.letter_spacing = max(-4.0, min(20.0, float(text.letter_spacing or 0.0)))
    text.line_spacing = max(0.6, min(2.5, float(text.line_spacing or 1.0)))
    if text.align not in {"left", "center", "right"}:
        text.align = "left"
    request.text = text
    request.min_height = max(0, min(8000, int(request.min_height or 0)))

    if not (
        request.message.strip()
        or request.image is not None
        or request.qr
        or request.title
        or request.drawings
        or request.min_height
    ):
        raise ValueError("Nothing to print: provide a message, a title, an image, or a QR code.")

    # A drawing-only page should be blank paper under the annotations, not a
    # receipt with an automatic timestamp footer.
    if not (
        request.message.strip()
        or request.title
        or request.footer
        or request.image is not None
        or request.qr
    ):
        request.footer = ""

    book = FontBook(text)
    margin = 22 if style == "quote" else 18
    canvas = Canvas(
        width=width,
        margin=margin,
        book=book,
        photo_mode=request.photo_mode,
        darkness=request.darkness,
    )
    preserve = style in {"receipt", "task", "sticker"}
    blocks = _parse_blocks(request.message, preserve_lines=preserve)

    if style == "note":
        _render_note(canvas, request, book, blocks)
    elif style == "receipt":
        _render_receipt(canvas, request, book, blocks)
    elif style == "quote":
        _render_quote(canvas, request, book, blocks)
    elif style == "task":
        _render_task(canvas, request, book, blocks)
    else:
        _render_sticker(canvas, request, book, blocks)

    cropped = canvas.crop()
    photo_mask = canvas.photo_mask(cropped.height)
    if request.orientation == "vertical":
        cropped = _fit_width(cropped.transpose(Image.Transpose.ROTATE_270), width)
        photo_mask = _fit_width(photo_mask.transpose(Image.Transpose.ROTATE_270), width)
    if request.min_height:
        cropped = _pad_height(cropped, int(round(request.min_height * width / 384)))
    if request.drawings:
        cropped = _draw_drawings(cropped, request.drawings, book)

    # Text and line art are always pure black or white.  Photos were dithered by
    # prepare_image() unless photo mode is on, so their 0/255 values survive unchanged.
    solid = cropped.point(lambda p: 0 if p < 170 else 255)
    if request.photo_mode and request.image is not None:
        # Keep the continuous-tone photo; the MXW01 transport switches to its
        # 4bpp grayscale mode when it receives an L-mode image.  Quantizing to
        # the same 16 levels here makes the preview match the data that is
        # actually sent to the print head (0 = white, 15 = black).
        # Everything outside the photo stays solid, so captions do not print gray.
        toned = cropped.point(lambda p: 255 - (((255 - p) >> 4) * 17)).convert("L")
        outside = _pad_height(photo_mask, cropped.height).point(lambda p: 255 if p > 127 else 0)
        bw = Image.composite(solid, toned, outside)
    else:
        bw = solid.convert("1", dither=Image.Dither.NONE)
    return RenderedJob(
        image=bw,
        style=style,
        title=request.title or "",
        width=bw.width,
        height=bw.height,
        created_at=datetime.now().isoformat(timespec="seconds"),
        has_image=request.image is not None,
        has_qr=bool(request.qr),
        meta={
            "darkness": request.darkness,
            "feed_dots": request.feed_dots,
            "label_mode": request.label_mode,
            "source": request.source,
            "orientation": request.orientation,
            "photo_mode": request.photo_mode,
        },
    )


def render_png(request: PrintRequest) -> bytes:
    return render(request).png_bytes()


def image_from_base64(value: str) -> Image.Image:
    if "," in value and value.strip().lower().startswith("data:"):
        value = value.split(",", 1)[1]
    raw = base64.b64decode(value)
    return Image.open(io.BytesIO(raw))


def preview_data_url(image: Image.Image) -> str:
    out = io.BytesIO()
    image.save(out, format="PNG")
    return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode("ascii")
