"""The single "darkness" setting and what it means at each stage.

Darkness runs from 1 (light) to 5 (maximum).  It controls three things, because heat alone does
not give solid text on a 203 dpi head:

* ``heat``: how hot the MXW01 head runs (command A2, one byte).  Community drivers treat 93 as
  normal, 100-150 as dark, and warn that values above 150 can damage the paper.
* ``ink``: how far each letter's outline is thickened, as a fraction of the text size, so
  hairlines are not a single faint dot wide.
* ``gamma``: how strongly the mid-tones of photos are darkened.
"""

from __future__ import annotations

from dataclasses import dataclass

MIN_DARKNESS = 1
MAX_DARKNESS = 5
DEFAULT_DARKNESS = 3


@dataclass(frozen=True)
class DarknessLevel:
    name: str
    heat: int
    ink: float
    gamma: float
    line_width: int
    coarse: int  # 0..2, for LuckPrinter and ESC/POS printers


LEVELS: dict[int, DarknessLevel] = {
    1: DarknessLevel("Light", 75, 0.0, 0.85, 1, 0),
    2: DarknessLevel("Normal", 93, 0.0, 1.0, 1, 1),
    3: DarknessLevel("Dark", 115, 0.012, 1.15, 2, 2),
    4: DarknessLevel("Extra Dark", 130, 0.018, 1.35, 2, 2),
    5: DarknessLevel("Maximum", 150, 0.026, 1.6, 2, 2),
}


def clamp_darkness(value: int | None) -> int:
    if value is None:
        return DEFAULT_DARKNESS
    return max(MIN_DARKNESS, min(MAX_DARKNESS, int(value)))


def level(value: int | None) -> DarknessLevel:
    return LEVELS[clamp_darkness(value)]


def from_density(density: int) -> int:
    """Translate the old 0..2 density setting."""
    return {0: 1, 1: DEFAULT_DARKNESS, 2: MAX_DARKNESS}[max(0, min(2, int(density)))]
