from __future__ import annotations

import os
import re
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont

from .config import DATA_DIR

FONT_EXTENSIONS = {".ttf", ".otf", ".ttc", ".otc"}

# Font style names are wildly inconsistent between vendors, so classification
# is intentionally a simple keyword match.  It only needs to be good enough to
# pick the closest face when the user asks for "semibold italic".
_WEIGHT_RULES: tuple[tuple[str, int], ...] = (
    ("extra black", 950),
    ("ultra black", 950),
    ("extra bold", 800),
    ("ultra bold", 800),
    ("extrabold", 800),
    ("ultrabold", 800),
    ("semi bold", 600),
    ("semibold", 600),
    ("demi bold", 600),
    ("demibold", 600),
    ("extra light", 200),
    ("ultra light", 200),
    ("extralight", 200),
    ("ultralight", 200),
    ("semi light", 350),
    ("thin", 100),
    ("hairline", 100),
    ("light", 300),
    ("book", 400),
    ("regular", 400),
    ("normal", 400),
    ("medium", 500),
    ("black", 900),
    ("heavy", 900),
    ("bold", 700),
)


def _style_meta(style: str) -> tuple[int, bool]:
    lowered = re.sub(r"[\s_-]+", " ", (style or "").lower()).strip()
    italic = "italic" in lowered or "oblique" in lowered
    weight = 400
    for needle, value in _WEIGHT_RULES:
        if needle in lowered:
            weight = value
            break
    return weight, italic


def _font_directories() -> list[Path]:
    override = os.environ.get("THERMAL_FONT_DIRS", "")
    directories: list[Path] = [
        DATA_DIR / "fonts",
        Path.home() / "Library" / "Fonts",
        Path("/System/Library/Fonts"),
        Path("/System/Library/Fonts/Supplemental"),
        Path("/Library/Fonts"),
        Path("C:/Windows/Fonts"),
        Path.home() / ".fonts",
        Path.home() / ".local" / "share" / "fonts",
        Path("/usr/local/share/fonts"),
        Path("/usr/share/fonts"),
    ]
    if override:
        directories = [Path(p).expanduser() for p in override.split(os.pathsep) if p.strip()] + directories
    # Preserve order while dropping duplicates.
    seen: set[Path] = set()
    out: list[Path] = []
    for directory in directories:
        if directory in seen:
            continue
        seen.add(directory)
        if directory.is_dir():
            out.append(directory)
    return out


def _font_files(directories: Iterable[Path]) -> Iterable[Path]:
    for directory in directories:
        try:
            candidates = directory.rglob("*")
            for path in candidates:
                if path.suffix.lower() in FONT_EXTENSIONS and path.is_file():
                    yield path
        except OSError:
            # A font directory we cannot read should not hide the others.
            continue


@dataclass(frozen=True)
class FontVariant:
    family: str
    style: str
    path: str
    index: int
    weight: int
    italic: bool

    def as_dict(self) -> dict[str, object]:
        return {"style": self.style, "weight": self.weight, "italic": self.italic}


class FontCatalog:
    """A lightweight index of fonts installed on the machine running the daemon."""

    def __init__(self, extra_directories: Iterable[Path] | None = None) -> None:
        self.families: dict[str, list[FontVariant]] = {}
        directories = _font_directories()
        if extra_directories:
            directories = [*extra_directories, *directories]
        self._scan(directories)

    def _scan(self, directories: Iterable[Path]) -> None:
        for path in _font_files(directories):
            # .ttc/.otc files contain several faces.  Walking the indices is
            # cheap: Pillow raises as soon as the index no longer exists.
            for index in range(32):
                try:
                    probe = ImageFont.truetype(str(path), 12, index=index)
                    family, style = probe.getname()
                except Exception:
                    break
                family = (family or "").strip()
                style = (style or "Regular").strip()
                if not family:
                    if index == 0:
                        break
                    continue
                weight, italic = _style_meta(style)
                self.families.setdefault(family, []).append(
                    FontVariant(
                        family=family,
                        style=style,
                        path=str(path),
                        index=index,
                        weight=weight,
                        italic=italic,
                    )
                )
                if path.suffix.lower() not in {".ttc", ".otc"}:
                    break
        # Drop private dot-fonts and icon-only fonts with no usable variants.
        self.families = {
            name: variants
            for name, variants in self.families.items()
            if name and not name.startswith(".") and variants
        }

    @staticmethod
    def _kind(name: str) -> str:
        lowered = name.lower()
        if any(token in lowered for token in ("mono", "courier", "consol", "code", "menlo")):
            return "mono"
        if any(
            token in lowered
            for token in (
                "serif",
                "times",
                "georgia",
                "garamond",
                "baskerville",
                "palatino",
                "charter",
                "didot",
                "bodoni",
                "cambria",
                "iowan",
                "rockwell",
                "playfair",
                "lora",
                "merriweather",
            )
        ):
            return "serif"
        if any(token in lowered for token in ("symbol", "icon", "emoji", "dingbat", "wingding")):
            return "symbol"
        return "sans"

    def payload(self) -> list[dict[str, object]]:
        out: list[dict[str, object]] = []
        for name in sorted(self.families, key=str.casefold):
            variants = self.families[name]
            styles = sorted({variant.style for variant in variants}, key=str.casefold)
            weights = sorted({variant.weight for variant in variants})
            out.append(
                {
                    "name": name,
                    "kind": self._kind(name),
                    "styles": styles,
                    "weights": weights,
                    "has_bold": any(variant.weight >= 600 for variant in variants),
                    "has_italic": any(variant.italic for variant in variants),
                }
            )
        return out

    def match(self, family: str, weight: int = 400, italic: bool = False) -> FontVariant | None:
        variants = self.families.get(family)
        if not variants:
            return None

        def score(variant: FontVariant) -> tuple[int, int, str]:
            # A missing italic face is more noticeable than a slightly wrong
            # weight, so italic mismatches sort last.
            style_penalty = 0 if variant.italic == italic else 1000
            return (style_penalty + abs(variant.weight - weight), variant.weight, variant.style)

        return min(variants, key=score)


@lru_cache(maxsize=4)
def get_catalog(extra_directories: tuple[str, ...] = ()) -> FontCatalog:
    return FontCatalog([Path(path) for path in extra_directories])


def clear_catalog_cache() -> None:
    get_catalog.cache_clear()
