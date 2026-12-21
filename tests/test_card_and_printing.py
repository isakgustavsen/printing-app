import io
import json
from pathlib import Path

import pytest
from PIL import Image

from cardprint.card import CARD_LONG, CARD_SHORT, CardTemplate, RenderedCard, fit_text, render_card
from cardprint.fiona import CardHolder, PersonKind
from cardprint.printer import FolderPrinter, PrintResult
from cardprint.printer.evolis_backend import EvolisPrinter
from cardprint.service import CardService, PrintLog

from . import fake_evolis


def holder(**kw):
    base = dict(kind=PersonKind.VOLUNTEER, id="v1", name="Joe Cole", role="Box office", badge_type="Crew",
                edition="Volunteers 2027", qr_code="QR-1")
    return CardHolder(**{**base, **kw})


def jpeg(size=(400, 600), color=(200, 50, 50)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "JPEG")
    return buf.getvalue()


# -- rendering ---------------------------------------------------------------


@pytest.mark.parametrize("orientation,size", [("portrait", (CARD_SHORT, CARD_LONG)), ("landscape", (CARD_LONG, CARD_SHORT))])
def test_render_sizes(orientation, size):
    card = render_card(holder(), jpeg(), CardTemplate(orientation=orientation))
    assert card.front.size == size
    assert RenderedCard.for_printer(card.front).size == (CARD_LONG, CARD_SHORT)


def test_badge_colour_applied():
    t = CardTemplate(badge_colors={"CREW": "#ff0000"})
    img = render_card(holder(), None, t).front
    assert img.getpixel((5, 5)) == (255, 0, 0)  # top band
    assert render_card(holder(badge_type="Other"), None, t).front.getpixel((5, 5)) == (31, 41, 55)


def test_render_survives_missing_and_broken_data():
    render_card(holder(name="", role=None, badge_type=None, qr_code=None, edition=None), b"not an image")
    render_card(holder(name="A " * 80), None, CardTemplate(orientation="landscape"))


def test_fit_text_shrinks_then_ellipsizes():
    font_path = CardTemplate().font_bold
    lines, font = fit_text("Short", font_path, 500, 60, 20)
    assert lines == ["Short"] and font.size == 60
    lines, font = fit_text("word " * 50, font_path, 300, 40, 30, max_lines=2)
    assert len(lines) == 2 and lines[-1].endswith("…") and font.size == 30


def test_template_load(tmp_path: Path):
    Image.new("RGB", (10, 10)).save(tmp_path / "bg.png")
    (tmp_path / "t.json").write_text(json.dumps({"orientation": "landscape", "background": "bg.png",
                                                 "badge_colors": {"crew": "#00ff00"}}))
    t = CardTemplate.load(tmp_path / "t.json")
    assert t.orientation == "landscape" and Path(t.background).is_absolute()
    render_card(holder(), None, t)
    (tmp_path / "bad.json").write_text(json.dumps({"colour": "red"}))
    with pytest.raises(ValueError, match="colour"):
        CardTemplate.load(tmp_path / "bad.json")


# -- printers ----------------------------------------------------------------


def test_folder_printer(tmp_path):
    p = FolderPrinter(tmp_path)
    result = p.print_card(FolderPrinter.NAME, render_card(holder()))
    assert result.ok
    [f] = tmp_path.glob("*-front.png")
    with Image.open(f) as img:
        assert img.size == (CARD_LONG, CARD_SHORT)


@pytest.fixture
def evo():
    sim = fake_evolis.reset()
    return EvolisPrinter(fake_evolis), sim


def test_evolis_list_and_status(evo):
    p, sim = evo
    [info] = p.list_printers()
    assert (info.name, info.model, info.online) == ("Evolis Primacy 2", "Primacy_2", True)
    s = p.status("Evolis Primacy 2")
    assert s.ready and s.ribbon == "YMCKO" and s.ribbon_remaining == 180
    sim.flags = [fake_evolis._Flag.INF_FEEDER_NEAR_EMPTY, fake_evolis._Flag.CFG_BEZEL]
    sim.state = fake_evolis.State(fake_evolis._Major.WARNING)
    s = p.status("Evolis Primacy 2")
    assert s.ready and s.warnings == ["Card feeder is almost empty"]
    sim.state = fake_evolis.State(fake_evolis._Major.ERROR, fake_evolis._Minor.DEF_COVER_OPEN)
    s = p.status("Evolis Primacy 2")
    assert not s.ready and s.message == "Close the printer cover"
    sim.state = fake_evolis.State(fake_evolis._Major.OFF)
    assert "offline" in p.status("Evolis Primacy 2").message


def test_evolis_print_sends_landscape_bmp(evo):
    p, sim = evo
    result = p.print_card("Evolis Primacy 2", render_card(holder()))
    assert result.ok and result.code == "OK"
    [job] = sim.jobs
    assert job["images"] == {fake_evolis.CardFace.FRONT: ("BMP", (CARD_LONG, CARD_SHORT))}
    assert job["ribbon"] is None  # auto-detect
    assert sim.opened_with[-1] == ("Evolis Primacy 2", fake_evolis.OpenMode.AUTO)
    assert sim.closed == 1


def test_evolis_forced_ribbon_and_mode():
    sim = fake_evolis.reset()
    p = EvolisPrinter(fake_evolis, open_mode="DIRECT", ribbon="KBLACK")
    p.print_card("X", render_card(holder()))
    assert sim.jobs[0]["ribbon"] is fake_evolis.RibbonType.KBLACK
    assert sim.opened_with[0][1] is fake_evolis.OpenMode.DIRECT


def test_evolis_print_errors(evo):
    p, sim = evo
    sim.print_rc = fake_evolis.ReturnCode.PRINT_NEEDACTION
    sim.flags = [fake_evolis._Flag.WAR_FEEDER_EMPTY]
    r = p.print_card("X", render_card(holder()))
    assert not r.ok and r.code == "PRINT_NEEDACTION" and "Card feeder is empty" in r.message
    sim.print_rc = fake_evolis.ReturnCode.PRINT_EMECHANICAL
    r = p.print_card("X", render_card(holder()))
    assert not r.ok and "Mechanical" in r.message and sim.cleared_mechanical == 1


# -- service and log -----------------------------------------------------------


class FakeFiona:
    def __init__(self, h, photo=None, photo_error=None):
        self.h, self.photo, self.photo_error = h, photo, photo_error

    def get_card_holder(self, ref):
        return self.h

    def get_photo(self, h):
        from cardprint.fiona import FionaError

        if self.photo_error:
            raise FionaError(self.photo_error)
        return self.photo


def test_service_prepare_print_and_log(tmp_path):
    from cardprint.fiona.models import Attachment

    h = holder(photo=Attachment(None, None, None, "Image", "tok"))
    svc = CardService(FakeFiona(h, photo=jpeg()), log=PrintLog(tmp_path / "log.jsonl"))
    prepared = svc.prepare((PersonKind.VOLUNTEER, "v1"))
    assert prepared.photo and prepared.photo_error is None
    assert svc.log.printed(PersonKind.VOLUNTEER, "v1") == []
    assert svc.print(prepared, FolderPrinter(tmp_path / "out"), FolderPrinter.NAME).ok
    [entry] = svc.log.printed(PersonKind.VOLUNTEER, "v1")
    assert entry.name == "Joe Cole" and entry.printer == FolderPrinter.NAME


def test_service_photo_failure_is_not_fatal(tmp_path):
    from cardprint.fiona.models import Attachment

    h = holder(photo=Attachment(None, None, None, "Image", "tok"))
    prepared = CardService(FakeFiona(h, photo_error="expired"), log=PrintLog(tmp_path / "l")).prepare(("x", "y"))
    assert prepared.photo is None and prepared.photo_error == "expired"


def test_failed_and_raising_prints_are_logged(tmp_path):
    class Broken:
        def print_card(self, name, card):
            raise RuntimeError("usb unplugged")

    class Refuses:
        def print_card(self, name, card):
            return PrintResult(False, "Cover open")

    svc = CardService(FakeFiona(holder()), log=PrintLog(tmp_path / "log.jsonl"))
    prepared = svc.prepare(("x", "y"))
    assert "usb unplugged" in svc.print(prepared, Broken(), "P").message
    assert not svc.print(prepared, Refuses(), "P").ok
    assert len(svc.log.entries()) == 2
    assert svc.log.printed(PersonKind.VOLUNTEER, "v1") == []  # only successful prints count


def test_edited_name_is_rendered_printed_and_logged(tmp_path):
    svc = CardService(FakeFiona(holder()), log=PrintLog(tmp_path / "log.jsonl"))
    prepared = svc.prepare(("x", "y"))
    original = prepared.card.front.tobytes()

    svc.set_name(prepared, "  Joseph   Cole ")
    assert prepared.name_override == "Joseph Cole"
    assert prepared.card_holder.name == "Joseph Cole" and prepared.holder.name == "Joe Cole"  # Fiona data kept
    assert prepared.card.front.tobytes() != original

    assert svc.print(prepared, FolderPrinter(tmp_path / "out"), FolderPrinter.NAME).ok
    [entry] = svc.log.printed(PersonKind.VOLUNTEER, "v1")  # still found by Fiona id
    assert entry.name == "Joseph Cole"

    svc.set_name(prepared, "Joe Cole")  # typing Fiona's name back clears the override
    assert prepared.name_override is None
    assert prepared.card.front.tobytes() == original


# -- artwork template (TIFF 2027, pre-printed cards) -----------------------------


@pytest.fixture(scope="module")
def tiff():
    return CardTemplate.bundled("tiff2027")


def _dark_bbox(img):
    """Bounding box of non-white pixels."""
    return Image.eval(img.convert("L"), lambda v: 255 if v < 200 else 0).getbbox()


def _inside(inner, outer):
    return inner[0] >= outer[0] and inner[1] >= outer[1] and inner[2] <= outer[2] and inner[3] <= outer[3]


@pytest.mark.parametrize("badge,design", [("AAA", "AAA"), ("Staff", "Staff"), ("Crew", "Staff"), ("Press", "Press"),
                                          ("Parter", "Partner"), ("partner", "Partner"), ("Industry badge", "Industry"),
                                          ("Guest", "Guest"), ("Affiliated", "Affiliated")])
def test_tiff_design_per_badge(tiff, badge, design):
    assert tiff.design_for(badge).name == design


def test_tiff_volunteers_without_badge_get_staff(tiff):
    assert tiff.design_for(None, volunteer=True).name == "Staff"
    assert render_card(holder(badge_type=None), None, tiff).design.name == "Staff"


def test_tiff_unknown_badge_still_renders(tiff):
    assert tiff.design_for("Jury") is None and tiff.design_for(None) is None
    card = render_card(holder(kind=PersonKind.ACCREDITATION, badge_type="Jury"), None, tiff)
    assert card.design is None and _inside(_dark_bbox(card.print_front), tiff.front_box)


def test_tiff_preprinted_prints_only_inside_the_boxes(tiff):
    h = holder(kind=PersonKind.ACCREDITATION, name="Ingrid Margrethe Johansen-Kristiansen", organisation="Norsk Filminstitutt",
               role="Senior Festival Programmer", badge_type="Industry", qr_code="UTFNuTv9w3KB0Uzhw6B4NLKeQXUsth0m",
               ref_code="46BJCKPGJ3")
    card = render_card(h, None, tiff)
    assert card.front.size == (CARD_SHORT, CARD_LONG) and card.back.size == (CARD_LONG, CARD_SHORT)
    # preview has the artwork; the printed faces are white apart from the variable parts
    assert card.front.getpixel((5, 5)) != (255, 255, 255)
    assert _inside(_dark_bbox(card.print_front), tiff.front_box)
    qr_and_code = (tiff.back_qr_box[0], tiff.back_qr_box[1], tiff.back_code_box[2], tiff.back_code_box[3])
    assert _inside(_dark_bbox(card.print_back), qr_and_code)
    assert _dark_bbox(card.print_back.crop(tiff.back_code_box)) is not None  # ticket code drawn
    front, back = card.printer_images()
    assert front.size == back.size == (CARD_LONG, CARD_SHORT)


def test_tiff_front_text_order_and_sizes(tiff):
    """Name on top, then title (smallest), then company (a bit larger than the title)."""
    h = holder(kind=PersonKind.ACCREDITATION, name="Joe Cole", organisation="Variety", role="Critic", badge_type="Press")
    img = render_card(h, None, tiff).print_front.crop(tiff.front_box).convert("L")
    rows = [y for y in range(img.height) if any(img.getpixel((x, y)) < 128 for x in range(img.width))]
    bands, start = [], rows[0]  # runs of rows with ink = text lines
    for a, b in zip(rows, rows[1:] + [None]):
        if b is None or b - a > 3:
            bands.append(a - start + 1)
            start = b
    name_h, title_h, company_h = bands
    assert name_h > company_h > title_h


def test_tiff_missing_codes_leave_back_blank(tiff):
    card = render_card(holder(qr_code=None, ref_code=None), None, tiff)
    assert _dark_bbox(card.print_back) is None


def test_rotation_options(tiff):
    from dataclasses import replace as dc_replace

    h = holder(qr_code="Q", ref_code="CODE")
    plain = render_card(h, None, tiff).printer_images()
    flipped = render_card(h, None, dc_replace(tiff, rotate_front_180=True, rotate_back_180=True)).printer_images()
    assert flipped[0].tobytes() == plain[0].rotate(180).tobytes()
    assert flipped[1].tobytes() == plain[1].rotate(180).tobytes()


def test_folder_printer_writes_both_sides(tmp_path, tiff):
    assert FolderPrinter(tmp_path).print_card(FolderPrinter.NAME, render_card(holder(qr_code="Q"), None, tiff)).ok
    assert len(list(tmp_path.glob("*-front.png"))) == len(list(tmp_path.glob("*-back.png"))) == 1


def test_evolis_prints_duplex(evo, tiff):
    p, sim = evo
    assert p.print_card("Evolis Primacy 2", render_card(holder(qr_code="Q"), None, tiff)).ok
    assert set(sim.jobs[-1]["images"]) == {fake_evolis.CardFace.FRONT, fake_evolis.CardFace.BACK}


def test_artwork_template_validation(tmp_path):
    Image.new("RGB", (10, 10)).save(tmp_path / "a.png")
    good = {"layout": "artwork", "front_box": [1, 2, 30, 40], "designs": {"x": {"front": "a.png"}}}
    (tmp_path / "t.json").write_text(json.dumps(good))
    t = CardTemplate.load(tmp_path / "t.json")
    assert t.design_for("X").name == "x" and Path(t.design_for("x").front).is_absolute()
    for bad, match in [({**good, "front_box": [30, 2, 1, 40]}, "front_box"),
                       ({**good, "designs": {"x": {"front": "missing.png"}}}, "not found"),
                       ({**good, "designs": {"x": {"colour": "red"}}}, "colour"),
                       ({"layout": "artwork"}, "front_box")]:
        (tmp_path / "bad.json").write_text(json.dumps(bad))
        with pytest.raises(ValueError, match=match):
            CardTemplate.load(tmp_path / "bad.json")


def test_service_skips_photo_when_the_card_has_none(tmp_path, tiff):
    from cardprint.fiona.models import Attachment

    class NoPhoto(FakeFiona):
        def get_photo(self, h):
            raise AssertionError("photo should not be downloaded")

    h = holder(photo=Attachment(None, None, None, "Image", "tok"))
    prepared = CardService(NoPhoto(h), tiff, PrintLog(tmp_path / "l")).prepare(("x", "y"))
    assert prepared.photo is None and prepared.card.design.name == "Staff"


@pytest.mark.parametrize("code", ["46BJCKPGJ3", "UTFNuTv9w3KB0Uzhw6B4NLKeQXUsth0mblSQ0AdTRK4", "X" * 120])
def test_long_codes_wrap_inside_the_box_without_cutting(tiff, code):
    from cardprint.card.render import fit_code

    x0, y0, x1, y1 = tiff.back_code_box
    lines, font = fit_code(code, tiff.font_bold, x1 - x0 - 20, y1 - y0 - 20)
    assert "".join(lines) == code
    card = render_card(holder(qr_code=code, ref_code=code), None, tiff)
    ink = _dark_bbox(card.print_back.crop((x0, y0, x1, y1)))
    assert ink and ink[0] > 0 and ink[1] > 0 and ink[2] < x1 - x0 and ink[3] < y1 - y0  # stays in the box


def test_evolis_duplex_is_requested_and_logged(evo, tiff, caplog):
    import logging

    p, sim = evo
    with caplog.at_level(logging.INFO, logger="cardprint.printer.evolis_backend"):
        assert p.print_card("Evolis Primacy 2", render_card(holder(qr_code="Q"), None, tiff)).ok
    assert sim.jobs[-1]["settings"][fake_evolis.SettingKey.Duplex] == "HORIZONTAL"
    assert "hasFlip=True" in caplog.text and "Duplex=HORIZONTAL" in caplog.text


def test_evolis_single_sided_card_does_not_ask_for_duplex(evo):
    p, sim = evo
    assert p.print_card("Evolis Primacy 2", render_card(holder())).ok  # classic layout: front only
    assert fake_evolis.SettingKey.Duplex not in sim.jobs[-1]["settings"]


def test_evolis_refuses_double_sided_without_flip_module(evo, tiff):
    p, sim = evo
    sim.info.hasFlip = False
    result = p.print_card("Evolis Primacy 2", render_card(holder(qr_code="Q"), None, tiff))
    assert not result.ok and result.code == "NO_FLIP" and "second card" in result.message
    assert sim.jobs == []  # no card wasted
    st = p.status("Evolis Primacy 2")
    assert st.duplex is False and st.model == "Primacy 2"


def test_evolis_duplex_setting_refused(evo, tiff):
    p, sim = evo
    sim.accept_duplex = False
    result = p.print_card("Evolis Primacy 2", render_card(holder(qr_code="Q"), None, tiff))
    assert not result.ok and result.code == "DUPLEX_REFUSED" and sim.jobs == []



# -- two passes on a printer without the flip module ------------------------------


def test_evolis_reports_duplex_capability(evo):
    p, sim = evo
    assert p.duplex("Evolis Primacy 2") is True
    sim.info.hasFlip = False
    assert p.duplex("Evolis Primacy 2") is False


def test_evolis_second_pass_uses_manual_feed(evo, tiff):
    p, sim = evo
    sim.info.hasFlip = False
    front, back = render_card(holder(qr_code="Q"), None, tiff).printer_images()
    assert p.print_side("Evolis Primacy 2", front).ok
    assert p.print_side("Evolis Primacy 2", back, manual_insert=True).ok
    first, second = sim.jobs
    assert set(first["images"]) == set(second["images"]) == {fake_evolis.CardFace.FRONT}  # single-sided jobs
    assert fake_evolis.SettingKey.Duplex not in first["settings"] | second["settings"]
    assert fake_evolis.SettingKey.GInputTray not in first["settings"] and first["timeout"] is None
    assert second["settings"][fake_evolis.SettingKey.GInputTray] == "MANUAL" and second["timeout"] >= 60_000


def _two_pass_service(tmp_path, tiff, sim):
    sim.info.hasFlip = False
    svc = CardService(FakeFiona(holder(qr_code="Q", ref_code="Q")), tiff, PrintLog(tmp_path / "log.jsonl"))
    return svc, svc.prepare(("x", "y"))


def test_two_passes_log_one_card_when_both_sides_are_done(tmp_path, evo, tiff):
    p, sim = evo
    svc, prepared = _two_pass_service(tmp_path, tiff, sim)
    assert svc.needs_two_passes(prepared, p, "Evolis Primacy 2")
    assert svc.print_first_pass(prepared, p, "Evolis Primacy 2").ok
    assert svc.log.entries() == []  # front alone is not a printed card
    result = svc.print_second_pass(prepared, p, "Evolis Primacy 2")
    assert result.ok and "two passes" in result.message
    [entry] = svc.log.printed(PersonKind.VOLUNTEER, "v1")
    assert entry.ok and len(sim.jobs) == 2


def test_two_passes_abandoned_back_is_not_a_printed_card(tmp_path, evo, tiff):
    p, sim = evo
    svc, prepared = _two_pass_service(tmp_path, tiff, sim)
    svc.print_first_pass(prepared, p, "Evolis Primacy 2")
    sim.print_rc = fake_evolis.ReturnCode.PRINT_NEEDACTION
    assert not svc.print_second_pass(prepared, p, "Evolis Primacy 2").ok  # can be retried
    svc.abandon_second_pass(prepared, "Evolis Primacy 2", "card jammed")
    [entry] = svc.log.entries()
    assert not entry.ok and "back not printed (card jammed)" in entry.message
    assert svc.log.printed(PersonKind.VOLUNTEER, "v1") == []


def test_two_passes_only_when_needed(tmp_path, evo, tiff):
    p, sim = evo
    svc = CardService(FakeFiona(holder(qr_code="Q")), tiff, PrintLog(tmp_path / "l"))
    prepared = svc.prepare(("x", "y"))
    assert not svc.needs_two_passes(prepared, p, "Evolis Primacy 2")  # printer has the flip module
    sim.info.hasFlip = False
    assert svc.needs_two_passes(prepared, p, "Evolis Primacy 2")
    svc.manual_duplex = False  # CARDPRINT_MANUAL_DUPLEX=0: refuse instead
    assert not svc.needs_two_passes(prepared, p, "Evolis Primacy 2")
    assert svc.print(prepared, p, "Evolis Primacy 2").code == "NO_FLIP"
    single = CardService(FakeFiona(holder()), log=PrintLog(tmp_path / "m")).prepare(("x", "y"))  # no back
    svc.manual_duplex = True
    assert not svc.needs_two_passes(single, p, "Evolis Primacy 2")


def test_folder_printer_single_sided_mode(tmp_path, tiff):
    p = FolderPrinter(tmp_path, duplex=False)
    svc = CardService(FakeFiona(holder(qr_code="Q")), tiff, PrintLog(tmp_path / "l"))
    prepared = svc.prepare(("x", "y"))
    assert svc.needs_two_passes(prepared, p, FolderPrinter.NAME)
    assert svc.print_first_pass(prepared, p, FolderPrinter.NAME).ok
    assert svc.print_second_pass(prepared, p, FolderPrinter.NAME).ok
    assert len(list(tmp_path.glob("*-first-pass.png"))) == len(list(tmp_path.glob("*-second-pass.png"))) == 1
