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
