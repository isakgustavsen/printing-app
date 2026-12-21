"""Draws a card for one CardHolder with Pillow."""

from __future__ import annotations

import io
from dataclasses import dataclass
from functools import lru_cache

import segno
from PIL import Image, ImageDraw, ImageFont, ImageOps

from ..fiona.models import CardHolder, PersonKind
from .template import CARD_LONG, CARD_SHORT, DPI, Box, CardTemplate, Design

WHITE = (255, 255, 255)
TEXT = (17, 24, 39)
MUTED = (75, 85, 99)
PLACEHOLDER = (209, 213, 219)


@dataclass
class RenderedCard:
    front: Image.Image  # preview, in the template's orientation
    back: Image.Image | None = None
    # What is printed, when it differs from the preview (pre-printed card stock: no artwork).
    print_front: Image.Image | None = None
    print_back: Image.Image | None = None
    design: Design | None = None  # the artwork used, for "artwork" templates
    rotate_front_180: bool = False
    rotate_back_180: bool = False

    def printer_images(self) -> tuple[Image.Image, Image.Image | None]:
        """The 1016x648 landscape bitmaps to send to the printer: front, and back if there is one."""
        front = self.for_printer(self.print_front if self.print_front is not None else self.front)
        if self.rotate_front_180:
            front = front.rotate(180)
        back_src = self.print_back if self.print_back is not None else self.back
        back = self.for_printer(back_src) if back_src is not None else None
        if back is not None and self.rotate_back_180:
            back = back.rotate(180)
        return front, back

    @staticmethod
    def for_printer(img: Image.Image) -> Image.Image:
        """Landscape 1016x648 RGB, the bitmap size Evolis printers expect."""
        if img.width < img.height:
            img = img.rotate(90, expand=True)
        if img.size != (CARD_LONG, CARD_SHORT):
            img = img.resize((CARD_LONG, CARD_SHORT), Image.LANCZOS)
        return img.convert("RGB")

    def save(self, front_path: str, back_path: str | None = None) -> None:
        """Save the printer bitmaps."""
        front, back = self.printer_images()
        front.save(front_path, dpi=(DPI, DPI))
        if back is not None and back_path:
            back.save(back_path, dpi=(DPI, DPI))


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


def fit_code(
    code: str, font_path: str, max_width: int, max_height: int, max_size: int = 52, min_size: int = 8
) -> tuple[list[str], ImageFont.FreeTypeFont]:
    """Largest size at which a code fits the box, split into even pieces over as many lines as fit.

    Codes have no spaces, so they are broken between characters, never cut off.
    """
    code = code.strip()
    for size in range(max_size, min_size - 1, -2):
        font = _font(font_path, size)
        line_h = sum(font.getmetrics())
        for n in range(1, len(code) + 1):
            if n * line_h > max_height:
                break
            per = -(-len(code) // n)  # ceil
            lines = [code[i : i + per] for i in range(0, len(code), per)]
            if all(_text_w(font, ln) <= max_width for ln in lines):
                return lines, font
    font = _font(font_path, min_size)
    per = max(1, max_width // max(1, _text_w(font, "W")))
    return [code[i : i + per] for i in range(0, len(code), per)], font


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
    if t.layout == "artwork":
        return render_artwork(holder, t)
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


# -- "artwork" layout: finished designs with blank boxes ----------------------------


def _artwork(path: str | None, size: tuple[int, int]) -> Image.Image:
    if path:
        return ImageOps.fit(Image.open(path).convert("RGB"), size, Image.LANCZOS)
    return Image.new("RGB", size, WHITE)


def _outline(img: Image.Image, box: Box | None) -> None:
    """Mark a box on a blank preview, so it is clear where things go when there is no artwork."""
    if box:
        ImageDraw.Draw(img).rectangle(box, outline=PLACEHOLDER, width=3)


def _draw_front_text(img: Image.Image, holder: CardHolder, t: CardTemplate) -> None:
    """Name on top (largest), then title (smallest), then company (a little larger than title)."""
    x0, y0, x1, y1 = t.front_box
    pad_x, pad_y = 30, 24
    width, height = (x1 - x0) - 2 * pad_x, (y1 - y0) - 2 * pad_y
    color = _hex(t.text_color)
    title = holder.role if t.show_role else None
    company = holder.organisation if t.show_organisation else None

    def layout(name_lines: int, name_max: int):
        blocks = []  # (lines, font, gap above)
        if holder.name:
            blocks.append((*fit_text(holder.name, t.font_bold, width, name_max, 34, max_lines=name_lines), 0))
        if title:
            blocks.append((*fit_text(title, t.font_regular, width, 28, 22, max_lines=1), 10))
        if company:
            blocks.append((*fit_text(company, t.font_regular, width, 34, 26, max_lines=1), 4))
        total = sum(len(lines) * int(sum(f.getmetrics()) * 1.05) + gap for lines, f, gap in blocks)
        return blocks, total

    # Prefer a large name on up to two lines; shrink until everything fits the box.
    for name_lines, name_max in ((2, 64), (2, 52), (1, 64), (1, 48), (1, 40)):
        blocks, total = layout(name_lines, name_max)
        if total <= height:
            break
    d = ImageDraw.Draw(img)
    y = y0 + pad_y + max(0, (height - total) // 2)  # block centred vertically in the box
    for lines, font, gap in blocks:
        y = _draw_lines(d, lines, font, x0 + pad_x, y + gap, width, color, spacing=1.05)


def _draw_back(img: Image.Image, holder: CardHolder, t: CardTemplate) -> None:
    color = _hex(t.text_color)
    if t.back_qr_box and holder.qr_code and t.show_qr:
        x0, y0, x1, y1 = t.back_qr_box
        pad = 14  # the white box is the quiet zone
        side = min(x1 - x0, y1 - y0) - 2 * pad
        qr = segno.make(holder.qr_code, error="m")
        modules = qr.symbol_size(border=0)[0]
        scale = max(1, side // modules)
        buf = io.BytesIO()
        qr.save(buf, kind="png", scale=scale, border=0, dark="#000", light="#fff")
        code = Image.open(io.BytesIO(buf.getvalue())).convert("RGB")
        if code.width > side:  # very long data: whole-pixel modules no longer fit
            code = code.resize((side, side), Image.NEAREST)
        img.paste(code, (x0 + (x1 - x0 - code.width) // 2, y0 + (y1 - y0 - code.height) // 2))
    if t.back_code_box and holder.ref_code:
        x0, y0, x1, y1 = t.back_code_box
        pad = 10
        lines, font = fit_code(holder.ref_code, t.font_bold, x1 - x0 - 2 * pad, y1 - y0 - 2 * pad)
        line_h = sum(font.getmetrics())
        y = (y0 + y1) // 2 - (line_h * len(lines)) // 2 + line_h // 2
        d = ImageDraw.Draw(img)
        for ln in lines:
            d.text(((x0 + x1) // 2, y), ln, font=font, fill=color, anchor="mm")
            y += line_h


def render_artwork(holder: CardHolder, t: CardTemplate) -> RenderedCard:
    """A card from finished artwork: name, title and company in the front box; QR code and printed code on the back."""
    design = t.design_for(holder.badge_type, volunteer=holder.kind is PersonKind.VOLUNTEER)
    front_size = t.size
    back_size = (CARD_LONG, CARD_SHORT)
    has_back = bool(t.back_qr_box or t.back_code_box or (design and design.back))

    front = _artwork(design.front if design else None, front_size)
    back = _artwork(design.back if design else None, back_size) if has_back else None
    if design is None or not design.front:
        _outline(front, t.front_box)
    if back is not None and (design is None or not design.back):
        _outline(back, t.back_qr_box)
        _outline(back, t.back_code_box)

    print_front = print_back = None
    if t.preprinted:
        print_front = Image.new("RGB", front_size, WHITE)
        print_back = Image.new("RGB", back_size, WHITE) if has_back else None

    for face in (front, print_front):
        if face is not None:
            _draw_front_text(face, holder, t)
    for face in (back, print_back):
        if face is not None:
            _draw_back(face, holder, t)

    return RenderedCard(front=front, back=back, print_front=print_front, print_back=print_back, design=design,
                        rotate_front_180=t.rotate_front_180, rotate_back_180=t.rotate_back_180)
