"""The Chrome extension's card must match the desktop app's: QR codes, boxes and badge types."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
import segno

from cardprint.card import CardTemplate

EXTENSION = Path(__file__).parents[1] / "extension"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")


def node(script: str, data=None):
    done = subprocess.run(["node", "-e", script], cwd=EXTENSION, input=json.dumps(data), capture_output=True,
                          text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


READ = "const input = JSON.parse(require('fs').readFileSync(0, 'utf8'));"


def test_qr_codes_match_segno(monkeypatch):
    # segno adds eight padding bits when the data already ends on a byte boundary; the standard (7.4.10) adds none.
    # Readers ignore padding, but the modules differ, so compare against segno with that corrected.
    monkeypatch.setattr("segno.encoder.write_padding_bits", lambda buff, version, length: buff.extend([0] * (-length % 8)))
    # Every version (1-40), all eight masks, padded and full codes, and non-ASCII text.
    capacity = [14, 26, 42, 62, 84, 106, 122, 152, 180, 213, 251, 287, 331, 362, 412, 450, 504, 560, 624, 666, 711,
                779, 857, 911, 997, 1059, 1125, 1190, 1264, 1370, 1452, 1538, 1628, 1722, 1809, 1911, 1989, 2099, 2213, 2331]
    cases = [("a1B-" * 600)[:n] for n in capacity] + ["Tromsø æøå", "https://example.com/t/ABC123?x=1"]
    cases = [(text, i % 8) for i, text in enumerate(cases)] + [("TIFF-2027-000123", m) for m in range(8)]
    ours = node(READ + "const Q = require('./qr.js');"
                "console.log(JSON.stringify(input.map(([t, m]) => Q.encode(t, m).map(r => r.map(Number).join('')))))", cases)
    for (text, mask), got in zip(cases, ours, strict=True):
        qr = segno.make(text, error="m", mode="byte", encoding="utf-8", mask=mask, boost_error=False, micro=False)
        assert got == ["".join(map(str, row)) for row in qr.matrix], f"{len(text)} characters, mask {mask}"


def test_template_matches_the_app():
    t = CardTemplate.bundled("tiff2027")
    got = node("const C = require('./card.js');"
               "console.log(JSON.stringify([C.FRONT_BOX, C.QR_BOX, C.CODE_BOX, C.DESIGNS, C.designFor('Industry badge'), C.designFor('?')]))")
    assert [tuple(b) for b in got[:3]] == [t.front_box, t.back_qr_box, t.back_code_box]
    assert got[3] == {k: d.name for k, d in t.designs.items()}
    assert got[4:] == ["Industry", None]
