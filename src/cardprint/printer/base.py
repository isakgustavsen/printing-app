"""Printer interface shared by the real Evolis backend and test/preview backends."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Protocol

from PIL import Image

from ..card.render import RenderedCard
from ..card.template import DPI


@dataclass(frozen=True)
class PrinterInfo:
    name: str  # what to pass back to status()/print_card()
    display_name: str
    model: str | None = None
    online: bool = True


@dataclass
class PrinterStatus:
    ready: bool
    message: str  # human-readable summary, shown in the UI
    ribbon: str | None = None  # ribbon description, e.g. "YMCKO"
    ribbon_remaining: int | None = None  # prints left
    warnings: list[str] = field(default_factory=list)
    duplex: bool | None = None  # can print both sides of a card (Evolis: flip module); None if unknown
    model: str | None = None


@dataclass
class PrintResult:
    ok: bool
    message: str
    code: str | None = None  # backend-specific code, e.g. Evolis ReturnCode name


class PrinterError(Exception):
    pass


class Printer(Protocol):
    def list_printers(self) -> list[PrinterInfo]: ...

    def status(self, printer: str) -> PrinterStatus: ...

    def print_card(self, printer: str, card: RenderedCard) -> PrintResult: ...

    def duplex(self, printer: str) -> bool | None:
        """Whether it prints both sides of a card in one job; None if unknown."""
        ...

    def print_side(self, printer: str, image: Image.Image, *, manual_insert: bool = False) -> PrintResult:
        """Print one printer-ready side (1016x648) as a single-sided job."""
        ...


class FolderPrinter:
    """Virtual printer: writes the exact bitmaps that would be sent to the printer.

    With ``duplex=False`` it behaves like a single-sided printer, to try the two-pass flow.
    """

    NAME = "Save to folder"

    def __init__(self, folder: str | Path, *, duplex: bool = True):
        self.folder = Path(folder)
        self._duplex = duplex

    def list_printers(self) -> list[PrinterInfo]:
        return [PrinterInfo(self.NAME, f"{self.NAME} ({self.folder})", model="virtual")]

    def status(self, printer: str) -> PrinterStatus:
        return PrinterStatus(ready=True, message=f"Ready (saving to {self.folder})", duplex=self._duplex)

    def print_card(self, printer: str, card: RenderedCard) -> PrintResult:
        self.folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        front = self.folder / f"{stamp}-front.png"
        card.save(str(front), str(self.folder / f"{stamp}-back.png"))
        return PrintResult(ok=True, message=f"Saved {front.name}")

    def duplex(self, printer: str) -> bool | None:
        return self._duplex

    def print_side(self, printer: str, image: Image.Image, *, manual_insert: bool = False) -> PrintResult:
        self.folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        path = self.folder / f"{stamp}-{'second' if manual_insert else 'first'}-pass.png"
        RenderedCard.for_printer(image).save(path, dpi=(DPI, DPI))
        return PrintResult(ok=True, message=f"Saved {path.name}")


def to_bmp(img: Image.Image, path: str | Path) -> None:
    """24-bit BMP at 300 DPI in Evolis bitmap size, as in the SDK examples."""
    RenderedCard.for_printer(img).save(path, format="BMP", dpi=(DPI, DPI))
