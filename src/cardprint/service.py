"""Ties Fiona, card rendering and printing together, and logs every print."""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

from platformdirs import user_data_dir

from .card import CardTemplate, RenderedCard, render_card
from .fiona import CardHolder, FionaClient, FionaError, PersonKind, PersonRef
from .printer import Printer, PrintResult

APP_NAME = "cardprint"


def data_dir() -> Path:
    """Per-user app data folder (e.g. %LOCALAPPDATA%\\cardprint on Windows, ~/Library/Application Support/cardprint on macOS)."""
    path = Path(user_data_dir(APP_NAME, appauthor=False))
    path.mkdir(parents=True, exist_ok=True)
    return path


@dataclass
class PreparedCard:
    holder: CardHolder
    photo: bytes | None
    card: RenderedCard
    photo_error: str | None = None
    name_override: str | None = None  # name typed in the app instead of Fiona's

    @property
    def card_holder(self) -> CardHolder:
        """The holder as it goes on the card: Fiona's data plus any name edited in the app."""
        if self.name_override is None:
            return self.holder
        return replace(self.holder, name=self.name_override)


@dataclass(frozen=True)
class PrintLogEntry:
    at: str
    kind: str
    id: str
    name: str
    printer: str
    ok: bool
    message: str


class PrintLog:
    """Append-only JSON-lines log of print attempts."""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else data_dir() / "print-log.jsonl"
        self._lock = threading.Lock()

    def add(self, holder: CardHolder, printer: str, result: PrintResult) -> PrintLogEntry:
        entry = PrintLogEntry(
            at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            kind=holder.kind.value,
            id=holder.id,
            name=holder.name,
            printer=printer,
            ok=result.ok,
            message=result.message,
        )
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry.__dict__, ensure_ascii=False) + "\n")
        return entry

    def entries(self) -> list[PrintLogEntry]:
        if not self.path.exists():
            return []
        out = []
        with self.path.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(PrintLogEntry(**json.loads(line)))
                except (json.JSONDecodeError, TypeError):
                    continue  # skip damaged lines rather than failing
        return out

    def printed(self, kind: PersonKind, id: str) -> list[PrintLogEntry]:
        """Successful prints for this person, oldest first."""
        return [e for e in self.entries() if e.ok and e.kind == kind.value and e.id == id]


class CardService:
    def __init__(self, fiona: FionaClient, template: CardTemplate | None = None, log: PrintLog | None = None,
                 *, manual_duplex: bool = True):
        self.fiona = fiona
        self.template = template or CardTemplate()
        self.log = log or PrintLog()
        self.manual_duplex = manual_duplex  # two passes on printers without the flip module

    def prepare(self, ref: PersonRef | tuple[PersonKind, str]) -> PreparedCard:
        """Fetch details (and the photo, if the card shows one) from Fiona and render the card.

        A failed photo download is not fatal.
        """
        holder = self.fiona.get_card_holder(ref)
        photo, photo_error = None, None
        if holder.photo and self.template.uses_photo:
            try:
                photo = self.fiona.get_photo(holder)
            except FionaError as e:
                photo_error = str(e)
        return PreparedCard(holder, photo, render_card(holder, photo, self.template), photo_error)

    def rerender(self, prepared: PreparedCard) -> PreparedCard:
        prepared.card = render_card(prepared.card_holder, prepared.photo, self.template)
        return prepared

    def set_name(self, prepared: PreparedCard, name: str) -> PreparedCard:
        """Print ``name`` on the card instead of Fiona's name; Fiona's own name clears the override."""
        name = " ".join(name.split())
        override = None if name == prepared.holder.name else name
        if override != prepared.name_override:
            prepared.name_override = override
            self.rerender(prepared)
        return prepared

    # -- printing -----------------------------------------------------------
    #
    # A card with a back goes out in one double-sided job when the printer has
    # the flip module. Without it (e.g. a single-sided Primacy 2) it takes two
    # passes: print_first_pass() prints the front, the operator turns the card
    # over and feeds it back in, and print_second_pass() prints the back. The
    # print log gets one entry for the card, once both sides are done (or the
    # back is abandoned), so a half-printed card never counts as printed.

    def needs_two_passes(self, prepared: PreparedCard, printer: Printer, printer_name: str) -> bool:
        if not self.manual_duplex or (prepared.card.back is None and prepared.card.print_back is None):
            return False
        duplex = getattr(printer, "duplex", None)
        return duplex is not None and duplex(printer_name) is False

    def print_first_pass(self, prepared: PreparedCard, printer: Printer, printer_name: str) -> PrintResult:
        front, _ = prepared.card.printer_images()
        try:
            result = printer.print_side(printer_name, front)
        except Exception as e:
            result = PrintResult(False, f"Print failed: {e}")
        if not result.ok:
            self.log.add(prepared.card_holder, printer_name, PrintResult(False, f"Front: {result.message}", result.code))
        return result

    def print_second_pass(self, prepared: PreparedCard, printer: Printer, printer_name: str) -> PrintResult:
        _, back = prepared.card.printer_images()
        try:
            result = printer.print_side(printer_name, back, manual_insert=True)
        except Exception as e:
            result = PrintResult(False, f"Print failed: {e}")
        if result.ok:
            result = PrintResult(True, "Printed (two passes)", result.code)
            self.log.add(prepared.card_holder, printer_name, result)
        return result  # a failed back can be retried; abandon_second_pass() logs giving up

    def abandon_second_pass(self, prepared: PreparedCard, printer_name: str, reason: str = "cancelled") -> None:
        self.log.add(prepared.card_holder, printer_name,
                     PrintResult(False, f"Front printed, back not printed ({reason})", "BACK_NOT_PRINTED"))

    def print(self, prepared: PreparedCard, printer: Printer, printer_name: str) -> PrintResult:
        holder, card = prepared.card_holder, prepared.card
        try:
            result = printer.print_card(printer_name, card)
        except Exception as e:  # never lose the log entry because a backend raised
            result = PrintResult(False, f"Print failed: {e}")
        self.log.add(holder, printer_name, result)  # logs the name that was printed
        return result
