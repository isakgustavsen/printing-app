"""``cardprint --self-test REPORT.json``: checks a build without Fiona or a printer.

Used by CI on the packaged app. It loads the card template and fonts, renders a
test card, loads the Evolis SDK (and its native library) and lists printers,
builds the main window, and writes and
reads a dummy value in the credential store. The report is written as JSON, because a windowed
Windows build has no console; the exit code is 0 when every check passed.
"""

from __future__ import annotations

import json
import platform
import sys
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any


def _checks() -> list[tuple[str, Callable[[], Any]]]:
    def template():
        from .app import load_template

        t = load_template()
        return {"layout": t.layout, "designs": len(t.designs), "preprinted": t.preprinted}

    def render():
        from .app import load_template
        from .card import render_card
        from .fiona import CardHolder, PersonKind

        h = CardHolder(PersonKind.ACCREDITATION, "self-test", "Self Test", organisation="Company", role="Title",
                       badge_type="Press", qr_code="SELFTEST-CODE-1234567890", ref_code="SELFTEST-CODE-1234567890")
        card = render_card(h, None, load_template())
        front, back = card.printer_images()
        assert front.size == (1016, 648) and back is not None and back.size == (1016, 648), (front.size, back)
        return {"design": card.design.name if card.design else None}

    def evolis():
        from .printer.evolis_backend import EvolisPrinter

        backend = EvolisPrinter()
        out = []
        for p in backend.list_printers():
            entry: dict[str, Any] = {"name": p.display_name, "model": p.model, "online": p.online}
            try:
                st = backend.status(p.name)
                entry.update(ready=st.ready, status=st.message, double_sided=st.duplex, ribbon=st.ribbon,
                             warnings=st.warnings)
            except Exception as e:  # report, do not fail the build check: printers come and go
                entry["status_error"] = f"{type(e).__name__}: {e}"
            out.append(entry)
        return {"printers": out}

    def window():
        from PySide6.QtCore import QThreadPool
        from PySide6.QtWidgets import QApplication

        from .app import Backends, MainWindow, load_template
        from .fiona import FionaClient
        from .service import CardService, PrintLog

        app = QApplication.instance() or QApplication([sys.argv[0]])
        fiona = FionaClient("https://invalid.local/api", "")
        try:
            MainWindow.reload_people = lambda self: None  # no network in a self-test
            w = MainWindow(CardService(fiona, load_template(), PrintLog(Path(app.applicationDirPath()) / "x")),
                           Backends(Path(app.applicationDirPath())), None)
            w.close()
            QThreadPool.globalInstance().waitForDone(10000)  # printer listing runs in the background
        finally:
            fiona.close()
        return {"qt_platform": app.platformName()}

    def settings():
        # Informational: a fresh install has no setup code yet. Reports only whether values exist.
        import os

        from . import credentials
        from .secrets import InfisicalSettings, env_file_candidates, load_env_file

        env_file = load_env_file()
        try:
            setup_code_saved = credentials.load() is not None
        except Exception as e:  # reported by the credential_store check
            setup_code_saved = f"unknown: {type(e).__name__}"
        return {
            "env_file_searched": [str(p) for p in env_file_candidates()],
            "env_file_loaded": str(env_file) if env_file else None,
            "infisical_configured": InfisicalSettings.from_env() is not None,
            "setup_code_saved": setup_code_saved,
            "fiona_in_environment": bool(os.environ.get("FIONA_XAPI_URL") and os.environ.get("FIONA_XAPI_KEY")),
        }

    def credential_store():
        from . import credentials

        return {"backend": credentials.check()}

    return [("template", template), ("render", render), ("evolis_sdk", evolis), ("window", window),
            ("credential_store", credential_store), ("settings", settings)]


def run(report_path: str) -> int:
    report: dict[str, Any] = {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "frozen": bool(getattr(sys, "frozen", False)),
        "checks": {},
    }
    ok = True
    for name, check in _checks():
        try:
            report["checks"][name] = {"ok": True, "result": check()}
        except Exception as e:
            ok = False
            report["checks"][name] = {"ok": False, "error": f"{type(e).__name__}: {e}",
                                      "traceback": traceback.format_exc()}
    report["ok"] = ok
    Path(report_path).write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0 if ok else 1
