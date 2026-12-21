"""Evolis printers through the Evolis Python SDK (``import evolis``).

The SDK is the ``evolis-sdk`` package on PyPI (a project dependency); it loads
the native libevolis (evolis.dll / libevolis.dylib). ``load_evolis()`` finds it:

1. an importable ``evolis`` package (installed or on PYTHONPATH), or
2. the folder in ``EVOLIS_SDK_PATH`` (the folder that contains ``evolis/``).

API reference: https://sdk.evolis.com/doc/doc-python/evolis.html
"""

from __future__ import annotations

import importlib
import logging
import os
import sys
import tempfile
import threading
from pathlib import Path
from types import ModuleType
from typing import Any

from PIL import Image

from ..card.render import RenderedCard
from .base import PrinterError, PrinterInfo, PrinterStatus, PrintResult, to_bmp

log = logging.getLogger(__name__)

NO_FLIP_MESSAGE = (
    "This printer cannot print double-sided (the SDK reports no flip/duplex module), so the back would come "
    "out on a second card. Nothing was printed."
)

MANUAL_FEED_TIMEOUT_MS = 3 * 60_000  # how long the second pass waits for the turned card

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

    def __init__(self, evolis: ModuleType | None = None, *, open_mode: str = "AUTO", ribbon: str | None = None,
                 manual_input: str = "MANUAL"):
        self.ev = evolis or load_evolis()
        self.open_mode = open_mode
        self.ribbon = ribbon
        self.manual_input = manual_input  # GInputTray for the second pass: MANUAL (card by card) or FEEDER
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

    @staticmethod
    def _info(co: Any) -> Any | None:
        """Printer model and options (``evolis.PrinterInfo``), or None if the printer does not say."""
        try:
            return co.get_info()
        except Exception:
            return None

    @staticmethod
    def _describe(info: Any | None) -> str:
        if info is None:
            return "printer info unavailable"
        fields = ("modelName", "fwVersion", "serialNumber", "hasFlip", "isRetransfer")
        return ", ".join(f"{f}={getattr(info, f, '?')}" for f in fields)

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
            info = self._info(co)
            duplex = getattr(info, "hasFlip", None) if info is not None else None
            model = getattr(info, "modelName", None) if info is not None else None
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
            return PrinterStatus(ready, msg, ribbon_desc, remaining, warnings, duplex=duplex, model=model)
        finally:
            co.close()

    def print_card(self, printer: str, card: RenderedCard) -> PrintResult:
        """Print the card in one job: both sides if it has a back (needs the flip module)."""
        front, back = card.printer_images()
        return self._print_job(printer, front, back)

    def duplex(self, printer: str) -> bool | None:
        """Whether the printer can print both sides of a card (has the flip module); None if unknown."""
        try:
            co = self._connect(printer)
        except PrinterError:
            return None
        try:
            info = self._info(co)
            return None if info is None else bool(getattr(info, "hasFlip", False))
        finally:
            co.close()

    def print_side(self, printer: str, image: Image.Image, *, manual_insert: bool = False) -> PrintResult:
        """Print one side as a single-sided job. For two passes on a printer without the flip module:
        the second pass takes the turned card from card-by-card (manual) feeding."""
        return self._print_job(printer, image, None, input_tray=self.manual_input if manual_insert else None,
                               timeout_ms=MANUAL_FEED_TIMEOUT_MS if manual_insert else None)

    def _print_job(self, printer: str, front_img: Image.Image, back_img: Image.Image | None, *,
                   input_tray: str | None = None, timeout_ms: int | None = None) -> PrintResult:
        with self._lock, tempfile.TemporaryDirectory(prefix="cardprint-") as tmp:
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
                info = self._info(co)
                log.info("Printing on %s (%s), %s%s", printer, self._describe(info),
                         "double-sided" if back is not None else "single-sided",
                         f", input tray {input_tray}" if input_tray else "")
                if back is not None and info is not None and not getattr(info, "hasFlip", True):
                    return PrintResult(False, NO_FLIP_MESSAGE, "NO_FLIP")
                if self.ribbon:
                    ps = self.ev.PrintSession(co, getattr(self.ev.RibbonType, self.ribbon))
                else:
                    ps = self.ev.PrintSession(co)
                if not ps.set_image(self.ev.CardFace.FRONT, str(front)):
                    return self._fail(ps.get_last_error(), co)
                if back is not None:
                    if not ps.set_image(self.ev.CardFace.BACK, str(back)):
                        return self._fail(ps.get_last_error(), co)
                    # Both sides on one card. The SDK should turn this on for a back image, but say it outright.
                    if not ps.set_setting(self.ev.SettingKey.Duplex, "HORIZONTAL"):
                        return PrintResult(False, "The printer refused double-sided printing (Duplex setting)",
                                           "DUPLEX_REFUSED")
                if input_tray:
                    # A setting of this job only; the printer's own configuration is left alone.
                    if not ps.set_setting(self.ev.SettingKey.GInputTray, input_tray):
                        return PrintResult(False, f"The printer refused card input from '{input_tray}'",
                                           "INPUT_TRAY_REFUSED")
                log.info("Print settings: Duplex=%s GDuplexType=%s GInputTray=%s", self._setting(ps, "Duplex"),
                         self._setting(ps, "GDuplexType"), self._setting(ps, "GInputTray"))
                rc = ps.print(timeout_ms) if timeout_ms else ps.print()
                log.info("Print result: %s", getattr(rc, "name", rc))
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

    def _setting(self, ps: Any, key: str) -> str | None:
        try:
            return ps.get_setting(getattr(self.ev.SettingKey, key))
        except Exception:
            return None

    def _fail(self, rc: Any, co: Any) -> PrintResult:
        name = getattr(rc, "name", str(rc))
        msg = RETURN_CODE_MESSAGES.get(name, f"Print failed ({name})")
        if name in ("ENEEDACTION", "PRINT_NEEDACTION"):
            parts = [self._state_message(co), *self._status_warnings(co)]
            detail = ", ".join(dict.fromkeys(p for p in parts if p))
            if detail:
                msg = f"{msg}: {detail}"
        return PrintResult(False, msg, name)
