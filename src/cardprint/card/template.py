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

``"layout": "artwork"`` uses finished card designs instead (one front and back
image per badge type) and prints into their blank boxes::

    {
      "layout": "artwork",
      "preprinted": true,
      "front_box": [47, 689, 604, 971],
      "back_qr_box": [605, 165, 884, 444],
      "back_code_box": [605, 463, 884, 556],
      "designs": {
        "press": {"name": "Press", "front": "press.jpg", "back": "back-press.jpg"},
        "crew": {"name": "Staff", "front": "staff.jpg", "back": "back-all-areas.jpg"}
      }
    }

Boxes are [left, top, right, bottom] in pixels on the face at 300 DPI (front
648x1016 portrait, back 1016x648 landscape). With ``preprinted`` the cards
already carry the artwork: it is shown in the preview, and only the name, QR
code and its text are printed. ``scripts/extract_artwork.py`` makes the
images and measures the boxes from a print-ready PDF.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, fields
from importlib import resources
from pathlib import Path
from typing import Any, Literal

# CR80 card at 300 DPI, full bleed, as used by Evolis printers.
CARD_LONG = 1016
CARD_SHORT = 648
DPI = 300

_FONTS = resources.files("cardprint") / "assets" / "fonts"
_TEMPLATES = resources.files("cardprint") / "assets" / "templates"

Box = tuple[int, int, int, int]


@dataclass(frozen=True)
class Design:
    """Artwork for one badge type."""

    name: str  # shown to the operator, e.g. "Press": which card stock to load
    front: str | None = None
    back: str | None = None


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

    # -- "artwork" layout --
    layout: Literal["classic", "artwork"] = "classic"
    preprinted: bool = False  # cards already carry the artwork: print only the variable parts
    designs: dict[str, Design] = field(default_factory=dict)  # badge type (case-insensitive) -> artwork
    volunteer_design: str | None = None  # designs key for volunteers whose badge type has no design
    front_box: Box | None = None  # name, title and company go here
    back_qr_box: Box | None = None
    back_code_box: Box | None = None  # the code as text (CardHolder.ref_code)
    text_color: str = "#000000"
    # Printed faces are 1016x648 landscape; portrait fronts are turned 90° anticlockwise.
    # Turn a face another 180° if it comes out upside down on the pre-printed cards.
    rotate_front_180: bool = False
    rotate_back_180: bool = False

    @property
    def uses_photo(self) -> bool:
        return self.layout == "classic"

    def design_for(self, badge_type: str | None, *, volunteer: bool = False) -> Design | None:
        """The design for a badge type: exact (case-insensitive) match, then without a trailing "badge",
        then ``volunteer_design`` for volunteers, then "*"."""
        lowered = {k.lower(): v for k, v in self.designs.items()}
        key = (badge_type or "").strip().lower()
        candidates = [key, key.removesuffix(" badge").strip()]
        if volunteer and self.volunteer_design:
            candidates.append(self.volunteer_design.lower())
        for candidate in [*candidates, "*"]:
            if candidate and candidate in lowered:
                return lowered[candidate]
        return None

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
        data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        known = {f.name for f in fields(cls)}
        unknown = set(data) - known
        if unknown:
            raise ValueError(f"Unknown template keys in {path}: {', '.join(sorted(unknown))}")

        def resolve(p: str | None) -> str | None:
            if not p:
                return None
            full = p if Path(p).is_absolute() else str((path.parent / p).resolve())
            if not Path(full).is_file():
                raise ValueError(f"{path}: file not found: {p}")
            return full

        for key in ("background", "logo", "font_regular", "font_bold"):
            if data.get(key):
                data[key] = resolve(data[key])
        if data.get("orientation", "portrait") not in ("portrait", "landscape"):
            raise ValueError("orientation must be 'portrait' or 'landscape'")
        if data.get("layout", "classic") not in ("classic", "artwork"):
            raise ValueError("layout must be 'classic' or 'artwork'")
        designs = {}
        for badge, d in (data.get("designs") or {}).items():
            extra = set(d) - {"name", "front", "back"}
            if extra:
                raise ValueError(f"Unknown keys in design {badge!r}: {', '.join(sorted(extra))}")
            designs[badge] = Design(name=d.get("name") or badge, front=resolve(d.get("front")),
                                    back=resolve(d.get("back")))
        data["designs"] = designs
        for key in ("front_box", "back_qr_box", "back_code_box"):
            if data.get(key) is not None:
                box = data[key]
                if len(box) != 4 or not (box[0] < box[2] and box[1] < box[3]):
                    raise ValueError(f"{key} must be [left, top, right, bottom]")
                data[key] = tuple(int(v) for v in box)
        t = cls(**data)
        if t.layout == "artwork" and t.front_box is None:
            raise ValueError("layout 'artwork' needs front_box")
        if t.volunteer_design and t.volunteer_design.lower() not in {k.lower() for k in designs}:
            raise ValueError(f"volunteer_design {t.volunteer_design!r} is not one of the designs")
        return t

    @classmethod
    def bundled(cls, name: str) -> CardTemplate:
        """A template shipped with the app, in assets/templates/<name>/template.json."""
        return cls.load(Path(str(_TEMPLATES / name / "template.json")))
