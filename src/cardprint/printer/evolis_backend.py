"""Evolis printers through the Evolis Python SDK (``import evolis``).

The SDK is the ``evolis-sdk`` package on PyPI (a project dependency); it loads
the native libevolis (evolis.dll / libevolis.dylib). ``load_evolis()`` finds it:

1. an importable ``evolis`` package (installed or on PYTHONPATH), or
2. the folder in ``EVOLIS_SDK_PATH`` (the folder that contains ``evolis/``).

API reference: https://sdk.evolis.com/doc/doc-python/evolis.html
"""

from __future__ import annotations

import importlib
import os
import sys
import tempfile
import threading
from pathlib import Path
from types import ModuleType
from typing import Any

from ..card.render import RenderedCard
from .base import PrinterError, PrinterInfo, PrinterStatus, PrintResult, to_bmp

# Friendly messages for evolis.ReturnCode names.
RETURN_CODE_MESSAGES = {
    "OK": "Printed",
    "ETIMEOUT": "The printer did not answer in time",
    "ENEEDACTION": "The printer needs attention (ribbon, cover or card feeder)",
    "PRINT_NEEDACTION": "The printer needs attention (ribbon, cover or card feeder)",
    "SESSION_EBUSY": "The printer is busy with another job",
    "SESSION_ETIMEOUT": "Timed out waiting for the printer to become free",
    "PRINT_EDATA": "The printer rejected the card image",
    "PRINT_EMECHANICAL": "Mechanical error while printing (card jam?)",
    "PRINT_EUNKNOWNRIBBON": "Unknown or missing ribbon",
    "PRINT_ENOIMAGE": "No image was sent to the printer",
    "PRINTER_ENOCOM": "The printer is offline: check the cable/network and that it is switched on",
    "PRINTER_EOTHER": "The printer is in use by other software",
    "PRINTER_EBUSY": "The printer is busy with the system print queue",
    "PRINTER_NOSTATUS": "Could not read the printer status",
    "CARD_EINSERTION": "Could not insert a card: check the card feeder",
}

# Friendly messages for evolis.Status flag names.
STATUS_FLAG_MESSAGES = {
    "WAR_FEEDER_EMPTY": "Card feeder is empty",
    "WAR_COVER_OPEN": "Cover is open",
    "WAR_NO_RIBBON": "No ribbon installed",
    "WAR_RIBBON_ENDED": "Ribbon is used up",
    "WAR_REJECT_BOX_FULL": "Reject box is full",
    "WAR_FEEDER_OPEN": "Card feeder is open",
    "WAR_PRINTER_LOCKED": "Printer is locked",
    "INF_FEEDER_NEAR_EMPTY": "Card feeder is almost empty",
    "INF_RIBBON_LOW": "Ribbon is almost used up",
    "INF_CLEANING": "Printer needs cleaning",
    "ERR_MECHANICAL": "Mechanical error",
    "ERR_HOPPER_FULL": "Output hopper is full",
}

# Friendly messages for evolis.State.Minor names.
STATE_MINOR_MESSAGES = {
    "DEF_COVER_OPEN": "Close the printer cover",
    "PRINTER_NOT_SUPERVISED": "The printer is not supervised by the Evolis service",
}


def _humanize(name: str) -> str:
    return name.replace("_", " ").capitalize()


def load_evolis() -> ModuleType:
    try:
        return importlib.import_module("evolis")
    except ImportError:
        pass
    sdk = os.environ.get("EVOLIS_SDK_PATH")
    if sdk and Path(sdk, "evolis").is_dir():
        sys.path.insert(0, sdk)
        return importlib.import_module("evolis")
    raise PrinterError(
        "Evolis SDK not found. Install the Evolis Python SDK or set EVOLIS_SDK_PATH "
        "to the folder that contains the 'evolis' package."
    )


class EvolisPrinter:
    """Printer backend for Evolis card printers.

    ``open_mode`` is an ``evolis.OpenMode`` name: AUTO (default), DIRECT or
    SUPERVISED. ``ribbon`` is an ``evolis.RibbonType`` name to force a ribbon
    type; by default the SDK reads it from the printer.
    """

    def __init__(self, evolis: ModuleType | None = None, *, open_mode: str = "AUTO", ribbon: str | None = None):
        self.ev = evolis or load_evolis()
        self.open_mode = open_mode
        self.ribbon = ribbon
        self._lock = threading.Lock()  # one job at a time per app

    # -- helpers --------------------------------------------------------------

    def _connect(self, printer: str) -> Any:
        mode = getattr(self.ev.OpenMode, self.open_mode)
        co = self.ev.Connection(printer, mode)
        if co.get_state().major == self.ev.State.Major.OFF:
            co.close()
            raise PrinterError(f"{printer} is offline: check that it is switched on and connected")
        return co

    def _state_message(self, co: Any) -> str | None:
        try:
            state = co.get_state()
        except Exception:
            return None
        minor = getattr(getattr(state, "minor", None), "name", None)
        if minor and "READY" not in minor:
            return STATE_MINOR_MESSAGES.get(minor, _humanize(minor))
        return None

    def _status_warnings(self, co: Any) -> list[str]:
        try:
            status = co.get_status()
        except Exception:
            return []
        if status is None:
            return []
        flags = status.active_flags() if hasattr(status, "active_flags") else []
        out = []
        for f in flags:
            name = getattr(f, "name", str(f))
            if name.startswith(("WAR_", "ERR_", "INF_")):
                out.append(STATUS_FLAG_MESSAGES.get(name, _humanize(name.split("_", 1)[1])))
        return out

    # -- Printer protocol -----------------------------------------------------

    def list_printers(self) -> list[PrinterInfo]:
        devices = self.ev.Evolis.get_devices() or []
        result = []
        for d in devices:
            model = getattr(d, "model", None)
            result.append(
                PrinterInfo(
                    name=d.name,
                    display_name=getattr(d, "displayName", None) or d.name,
                    model=getattr(model, "name", None) if model is not None else None,
                    online=bool(getattr(d, "isOnline", True)),
                )
            )
        return result

    def status(self, printer: str) -> PrinterStatus:
        try:
            co = self._connect(printer)
        except PrinterError as e:
            return PrinterStatus(ready=False, message=str(e))
        try:
            state = co.get_state()
            major = state.major
            warnings = self._status_warnings(co)
            ribbon = co.get_ribbon_info()
            ribbon_desc = getattr(ribbon, "description", None) if ribbon else None
            remaining = getattr(ribbon, "remaining", None) if ribbon else None
            if major == self.ev.State.Major.READY:
                ready, msg = True, "Ready"
            elif major == self.ev.State.Major.WARNING:
                ready, msg = True, "Ready, with warnings"
            else:
                ready = False
                msg = self._state_message(co) or (warnings[0] if warnings else "Printer is not ready")
            return PrinterStatus(ready, msg, ribbon_desc, remaining, warnings)
        finally:
            co.close()

    def print_card(self, printer: str, card: RenderedCard) -> PrintResult:
        with self._lock, tempfile.TemporaryDirectory(prefix="cardprint-") as tmp:
            front_img, back_img = card.printer_images()
            front = Path(tmp, "front.bmp")
            to_bmp(front_img, front)
            back = None
            if back_img is not None:
                back = Path(tmp, "back.bmp")
                to_bmp(back_img, back)

            try:
                co = self._connect(printer)
            except PrinterError as e:
                return PrintResult(False, str(e), "PRINTER_ENOCOM")
            try:
                if self.ribbon:
                    ps = self.ev.PrintSession(co, getattr(self.ev.RibbonType, self.ribbon))
                else:
                    ps = self.ev.PrintSession(co)
                if not ps.set_image(self.ev.CardFace.FRONT, str(front)):
                    return self._fail(ps.get_last_error(), co)
                if back is not None and not ps.set_image(self.ev.CardFace.BACK, str(back)):
                    return self._fail(ps.get_last_error(), co)
                rc = ps.print()
                if rc == self.ev.ReturnCode.OK:
                    return PrintResult(True, "Printed", "OK")
                if getattr(rc, "name", "") == "PRINT_EMECHANICAL":
                    try:
                        co.clear_mechanical_errors()
                    except Exception:
                        pass
                return self._fail(rc, co)
            finally:
                co.close()

    def _fail(self, rc: Any, co: Any) -> PrintResult:
        name = getattr(rc, "name", str(rc))
        msg = RETURN_CODE_MESSAGES.get(name, f"Print failed ({name})")
        if name in ("ENEEDACTION", "PRINT_NEEDACTION"):
            parts = [self._state_message(co), *self._status_warnings(co)]
            detail = ", ".join(dict.fromkeys(p for p in parts if p))
            if detail:
                msg = f"{msg}: {detail}"
        return PrintResult(False, msg, name)
