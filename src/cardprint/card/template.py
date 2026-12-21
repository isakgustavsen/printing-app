"""Card template settings: what goes on the card and how it looks.

Templates can be loaded from JSON so the design can change without code
changes. Example::

    {
      "orientation": "portrait",
      "event_title": "My Festival 2027",
      "background": "artwork/front.png",
      "logo": "artwork/logo.png",
      "default_color": "#1f2937",
      "badge_colors": {"crew": "#e4572e", "press": "#2e86ab", "industry badge": "#6a4c93"},
      "show_qr": true
    }

Relative paths are resolved against the JSON file's folder.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, fields
from importlib import resources
from pathlib import Path
from typing import Literal

# CR80 card at 300 DPI, full bleed, as used by Evolis printers.
CARD_LONG = 1016
CARD_SHORT = 648
DPI = 300

_FONTS = resources.files("cardprint") / "assets" / "fonts"


def _font(name: str) -> str:
    return str(_FONTS / name)


@dataclass
class CardTemplate:
    orientation: Literal["portrait", "landscape"] = "portrait"
    event_title: str | None = None  # falls back to the Fiona edition/guestbook name
    background: str | None = None  # full-card artwork, scaled to fill
    logo: str | None = None  # drawn in the top band
    default_color: str = "#1f2937"
    badge_colors: dict[str, str] = field(default_factory=dict)  # badge type (case-insensitive) -> colour
    show_qr: bool = True
    show_role: bool = True
    show_organisation: bool = True
    font_regular: str = field(default_factory=lambda: _font("LiberationSans-Regular.ttf"))
    font_bold: str = field(default_factory=lambda: _font("LiberationSans-Bold.ttf"))

    @property
    def size(self) -> tuple[int, int]:
        return (CARD_SHORT, CARD_LONG) if self.orientation == "portrait" else (CARD_LONG, CARD_SHORT)

    def color_for(self, badge_type: str | None) -> str:
        if badge_type:
            lowered = {k.lower(): v for k, v in self.badge_colors.items()}
            if badge_type.lower() in lowered:
                return lowered[badge_type.lower()]
        return self.default_color

    @classmethod
    def load(cls, path: str | Path) -> CardTemplate:
        path = Path(path)
        data = json.loads(path.read_text(encoding="utf-8"))
        known = {f.name for f in fields(cls)}
        unknown = set(data) - known
        if unknown:
            raise ValueError(f"Unknown template keys in {path}: {', '.join(sorted(unknown))}")
        for key in ("background", "logo", "font_regular", "font_bold"):
            if data.get(key) and not Path(data[key]).is_absolute():
                data[key] = str((path.parent / data[key]).resolve())
        if data.get("orientation", "portrait") not in ("portrait", "landscape"):
            raise ValueError("orientation must be 'portrait' or 'landscape'")
        return cls(**data)
