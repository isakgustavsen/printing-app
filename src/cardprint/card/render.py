"""Draws a card for one CardHolder with Pillow."""

from __future__ import annotations

import io
from dataclasses import dataclass
from functools import lru_cache

import segno
from PIL import Image, ImageDraw, ImageFont, ImageOps

from ..fiona.models import CardHolder
from .template import CARD_LONG, CARD_SHORT, DPI, CardTemplate

WHITE = (255, 255, 255)
TEXT = (17, 24, 39)
MUTED = (75, 85, 99)
PLACEHOLDER = (209, 213, 219)


@dataclass
class RenderedCard:
    front: Image.Image  # in the template's orientation
    back: Image.Image | None = None

    @staticmethod
    def for_printer(img: Image.Image) -> Image.Image:
        """Landscape 1016x648 RGB, the bitmap size Evolis printers expect."""
        if img.width < img.height:
            img = img.rotate(90, expand=True)
        if img.size != (CARD_LONG, CARD_SHORT):
            img = img.resize((CARD_LONG, CARD_SHORT), Image.LANCZOS)
        return img.convert("RGB")

    def save(self, front_path: str, back_path: str | None = None) -> None:
        self.for_printer(self.front).save(front_path, dpi=(DPI, DPI))
        if self.back is not None and back_path:
            self.for_printer(self.back).save(back_path, dpi=(DPI, DPI))


@lru_cache(maxsize=64)
def _font(path: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, size)


def _hex(color: str) -> tuple[int, int, int]:
    c = color.lstrip("#")
    return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16))


def _on(color: tuple[int, int, int]) -> tuple[int, int, int]:
    """Readable text colour on a background colour."""
    r, g, b = color
    return TEXT if (0.299 * r + 0.587 * g + 0.114 * b) > 160 else WHITE


def _text_w(font: ImageFont.FreeTypeFont, text: str) -> int:
    return int(font.getlength(text))


def fit_text(
    text: str, font_path: str, max_width: int, max_size: int, min_size: int, max_lines: int = 2
) -> tuple[list[str], ImageFont.FreeTypeFont]:
    """Largest font size that fits ``text`` in ``max_lines`` lines of ``max_width``."""
    words = text.split()
    if not words:
        return [], _font(font_path, max_size)
    for size in range(max_size, min_size - 1, -2):
        font = _font(font_path, size)
        lines = _wrap(words, font, max_width)
        if len(lines) <= max_lines and all(_text_w(font, ln) <= max_width for ln in lines):
            return lines, font
    font = _font(font_path, min_size)
    lines = _wrap(words, font, max_width)
    if len(lines) > max_lines:
        # Merge what doesn't fit into the last line so the cut shows as "…".
        lines = lines[: max_lines - 1] + [" ".join(lines[max_lines - 1 :])]
    lines[-1] = _ellipsize(lines[-1], font, max_width)
    return lines, font


def fit_label(text: str, font_path: str, max_width: int, one_line: tuple[int, int], two_lines: tuple[int, int]):
    """Prefer one line (within the one_line size range); else two lines at two_lines sizes."""
    lines, font = fit_text(text, font_path, max_width, *one_line, max_lines=1)
    if not lines or not lines[-1].endswith("…") or text.endswith("…"):
        return lines, font
    return fit_text(text, font_path, max_width, *two_lines, max_lines=2)


def _wrap(words: list[str], font: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
    lines: list[str] = []
    cur = ""
    for w in words:
        trial = f"{cur} {w}".strip()
        if cur and _text_w(font, trial) > max_width:
            lines.append(cur)
            cur = w
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines


def _ellipsize(text: str, font: ImageFont.FreeTypeFont, max_width: int) -> str:
    if _text_w(font, text) <= max_width:
        return text
    while text and _text_w(font, text + "…") > max_width:
        text = text[:-1]
    return text.rstrip() + "…"


def _draw_lines(draw, lines, font, x, y, width, fill, align="center", spacing=1.1) -> int:
    """Draw lines starting at y; returns the y below the last line."""
    asc, desc = font.getmetrics()
    line_h = int((asc + desc) * spacing)
    for ln in lines:
        lx = x + (width - _text_w(font, ln)) // 2 if align == "center" else x
        draw.text((lx, y), ln, font=font, fill=fill)
        y += line_h
    return y


def _initials(name: str) -> str:
    parts = [p for p in name.split() if p[:1].isalpha()]
    if not parts:
        return "?"
    return (parts[0][0] + (parts[-1][0] if len(parts) > 1 else "")).upper()


def _photo(photo: bytes | None, size: tuple[int, int], name: str, template: CardTemplate) -> Image.Image:
    if photo:
        try:
            img = Image.open(io.BytesIO(photo))
            img = ImageOps.exif_transpose(img).convert("RGB")
            return ImageOps.fit(img, size, Image.LANCZOS, centering=(0.5, 0.35))
        except Exception:
            pass  # unreadable image: fall back to initials
    img = Image.new("RGB", size, PLACEHOLDER)
    d = ImageDraw.Draw(img)
    font = _font(template.font_bold, size[0] // 3)
    text = _initials(name)
    d.text(((size[0] - _text_w(font, text)) // 2, size[1] // 2), text, font=font, fill=WHITE, anchor="lm")
    return img


def _qr(data: str, size: int) -> Image.Image:
    qr = segno.make(data, error="m")
    buf = io.BytesIO()
    qr.save(buf, kind="png", scale=10, border=2)
    buf.seek(0)
    return Image.open(buf).convert("RGB").resize((size, size), Image.NEAREST)


def _paste_fit(canvas: Image.Image, path: str, box: tuple[int, int, int, int]) -> None:
    """Paste an image scaled to fit inside box (keeping aspect), centred, with transparency."""
    x0, y0, x1, y1 = box
    img = Image.open(path).convert("RGBA")
    img.thumbnail((x1 - x0, y1 - y0), Image.LANCZOS)
    canvas.paste(img, (x0 + (x1 - x0 - img.width) // 2, y0 + (y1 - y0 - img.height) // 2), img)


def render_card(holder: CardHolder, photo: bytes | None = None, template: CardTemplate | None = None) -> RenderedCard:
    t = template or CardTemplate()
    W, H = t.size
    if t.background:
        card = ImageOps.fit(Image.open(t.background).convert("RGB"), (W, H), Image.LANCZOS)
    else:
        card = Image.new("RGB", (W, H), WHITE)
    d = ImageDraw.Draw(card)
    accent = _hex(t.color_for(holder.badge_type))
    on_accent = _on(accent)
    margin = 40
    title = t.event_title or holder.edition or ""
    qr_data = holder.qr_code if t.show_qr else None

    if t.orientation == "portrait":
        top_h, bottom_h = 140, 150
        d.rectangle((0, 0, W, top_h), fill=accent)
        if t.logo:
            _paste_fit(card, t.logo, (margin, 20, W - margin, top_h - 20))
        elif title:
            lines, f = fit_text(title, t.font_bold, W - 2 * margin, 44, 24, max_lines=2)
            block = len(lines) * sum(f.getmetrics())
            _draw_lines(d, lines, f, margin, (top_h - block) // 2, W - 2 * margin, on_accent)

        pw, ph = 300, 400
        card.paste(_photo(photo, (pw, ph), holder.name, t), ((W - pw) // 2, top_h + 30))

        y = top_h + 30 + ph + 28
        lines, f = fit_text(holder.name, t.font_bold, W - 2 * margin, 64, 34, max_lines=2)
        y = _draw_lines(d, lines, f, margin, y, W - 2 * margin, TEXT, spacing=1.05)
        if t.show_organisation and holder.organisation:
            lines, f = fit_text(holder.organisation, t.font_regular, W - 2 * margin, 36, 24, max_lines=1)
            y = _draw_lines(d, lines, f, margin, y + 6, W - 2 * margin, TEXT)
        if t.show_role and holder.role:
            lines, f = fit_text(holder.role, t.font_regular, W - 2 * margin, 32, 22, max_lines=1)
            _draw_lines(d, lines, f, margin, y + 2, W - 2 * margin, MUTED)

        by = H - bottom_h
        d.rectangle((0, by, W, H), fill=accent)
        qr_box = bottom_h - 20
        text_w = W - 2 * margin - (qr_box + 20 if qr_data else 0)
        if holder.badge_type:
            lines, f = fit_label(holder.badge_type.upper(), t.font_bold, text_w, (52, 32), (36, 24))
            block = len(lines) * sum(f.getmetrics())
            _draw_lines(d, lines, f, margin, by + (bottom_h - block) // 2, text_w, on_accent,
                        align="left" if qr_data else "center")
        if qr_data:
            card.paste(_qr(qr_data, qr_box), (W - margin - qr_box, by + 10))
    else:
        top_h, bottom_h = 110, 100
        d.rectangle((0, 0, W, top_h), fill=accent)
        if t.logo:
            _paste_fit(card, t.logo, (margin, 15, W - margin, top_h - 15))
        elif title:
            lines, f = fit_text(title, t.font_bold, W - 2 * margin, 44, 24, max_lines=1)
            _draw_lines(d, lines, f, margin, (top_h - sum(f.getmetrics())) // 2, W - 2 * margin, on_accent)

        pw, ph = 270, 360
        py = top_h + (H - top_h - bottom_h - ph) // 2
        card.paste(_photo(photo, (pw, ph), holder.name, t), (margin, py))

        qr_size = 200 if qr_data else 0
        tx = margin + pw + 36
        tw = W - tx - margin - (qr_size + 24 if qr_data else 0)
        y = py + 10
        lines, f = fit_text(holder.name, t.font_bold, tw, 60, 30, max_lines=3)
        y = _draw_lines(d, lines, f, tx, y, tw, TEXT, align="left", spacing=1.05)
        if t.show_organisation and holder.organisation:
            lines, f = fit_text(holder.organisation, t.font_regular, tw, 34, 22, max_lines=2)
            y = _draw_lines(d, lines, f, tx, y + 10, tw, TEXT, align="left")
        if t.show_role and holder.role:
            lines, f = fit_text(holder.role, t.font_regular, tw, 30, 20, max_lines=1)
            _draw_lines(d, lines, f, tx, y + 4, tw, MUTED, align="left")
        if qr_data:
            card.paste(_qr(qr_data, qr_size), (W - margin - qr_size, py + (ph - qr_size) // 2))

        by = H - bottom_h
        d.rectangle((0, by, W, H), fill=accent)
        if holder.badge_type:
            lines, f = fit_text(holder.badge_type.upper(), t.font_bold, W - 2 * margin, 48, 24, max_lines=1)
            _draw_lines(d, lines, f, margin, by + (bottom_h - sum(f.getmetrics())) // 2, W - 2 * margin, on_accent)

    return RenderedCard(front=card)
