"""Desktop app: search Fiona, preview the card, print it."""

from __future__ import annotations

import logging
import os
import sys
import traceback
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from PIL import Image
from PIL.ImageQt import ImageQt
from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QAction, QKeySequence, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from .card import CardTemplate, RenderedCard
from .connection import connect
from .dialogs import ConnectionDialog, OptionsDialog
from .fiona import FionaClient, PeopleIndex, PersonKind, PersonRef
from .options import Options
from .printer import FolderPrinter, Printer, PrinterError, PrinterInfo
from .secrets import NotConfigured, load_env_file
from .service import CardService, PreparedCard, PrintLog, data_dir

KIND_LABEL = {PersonKind.VOLUNTEER: "Volunteer", PersonKind.ACCREDITATION: "Accredited"}


# -- background work -----------------------------------------------------------


class _Signals(QObject):
    done = Signal(object)
    failed = Signal(str)


class _Job(QRunnable):
    def __init__(self, fn: Callable[[], Any]):
        super().__init__()
        self.fn = fn
        self.signals = _Signals()

    def run(self) -> None:
        try:
            result = self.fn()
        except Exception as e:  # shown to the user, not raised in the worker thread
            self.signals.failed.emit(str(e) or e.__class__.__name__)
        else:
            self.signals.done.emit(result)


class Backends:
    """Printer backends: Evolis (if the SDK is available) plus the save-to-folder printer."""

    def __init__(self, folder: Path, options: Options | None = None):
        options = options or Options()
        # CARDPRINT_FOLDER_SINGLE_SIDED=1 makes "Save to folder" act like a single-sided printer (two passes).
        self.folder = FolderPrinter(folder, duplex=os.environ.get("CARDPRINT_FOLDER_SINGLE_SIDED") != "1")
        self.evolis: Printer | None = None
        self.evolis_error: str | None = None
        try:
            from .printer.evolis_backend import EvolisPrinter

            self.evolis = EvolisPrinter(
                open_mode=os.environ.get("CARDPRINT_EVOLIS_OPEN_MODE", "AUTO"),
                ribbon=os.environ.get("CARDPRINT_EVOLIS_RIBBON") or None,
                manual_input=options.get("manual_input", "MANUAL"),
            )
        except PrinterError as e:
            self.evolis_error = str(e)
        except Exception as e:  # e.g. native library failed to load
            self.evolis_error = f"Evolis SDK could not be loaded: {e}"

    def list(self) -> list[tuple[Printer, PrinterInfo]]:
        out: list[tuple[Printer, PrinterInfo]] = []
        if self.evolis is not None:
            out += [(self.evolis, info) for info in self.evolis.list_printers()]
        out += [(self.folder, info) for info in self.folder.list_printers()]
        return out


# -- main window -------------------------------------------------------------------


class MainWindow(QMainWindow):
    def __init__(self, service: CardService, backends: Backends, startup_error: str | None = None,
                 options: Options | None = None):
        super().__init__()
        self.options = options or Options()
        self._people_seq = 0
        self.service = service
        self.backends = backends
        self.index = PeopleIndex()
        self.pool = QThreadPool.globalInstance()
        self._jobs: set[_Job] = set()
        self._prepare_seq = 0
        self.prepared: PreparedCard | None = None
        self.printers: list[tuple[Printer, PrinterInfo]] = []

        self.setWindowTitle("Card printing")
        self.resize(1200, 760)
        self._build_ui()
        if startup_error:
            self._set_people_status(startup_error, error=True)
        else:
            self.reload_people()
        self.reload_printers()
        if backends.evolis_error:
            self.statusBar().showMessage(backends.evolis_error)

        self._status_timer = QTimer(self, interval=15000, timeout=self.refresh_printer_status)
        self._status_timer.start()

    # -- UI construction --

    def _build_ui(self) -> None:
        # printer bar
        self.printer_combo = QComboBox(minimumWidth=280)
        self.printer_combo.currentIndexChanged.connect(lambda _: self.refresh_printer_status())
        self.printer_status = QLabel("")
        refresh_printers = QPushButton("Refresh printers")
        refresh_printers.clicked.connect(self.reload_printers)
        printer_bar = QHBoxLayout()
        printer_bar.addWidget(QLabel("Printer:"))
        printer_bar.addWidget(self.printer_combo)
        printer_bar.addWidget(self.printer_status, 1)
        printer_bar.addWidget(refresh_printers)

        # left: search
        self.search = QLineEdit(placeholderText="Search by name (or paste an id)…", clearButtonEnabled=True)
        self.search.textChanged.connect(self.run_search)
        self.search.returnPressed.connect(self._open_first_result)
        self.kind_group = QButtonGroup(self)
        kind_row = QHBoxLayout()
        for i, (label, kind) in enumerate(
            [("All", None), ("Volunteers", PersonKind.VOLUNTEER), ("Accredited", PersonKind.ACCREDITATION)]
        ):
            rb = QRadioButton(label)
            rb.setProperty("kind", kind)
            rb.setChecked(i == 0)
            self.kind_group.addButton(rb)
            kind_row.addWidget(rb)
        kind_row.addStretch(1)
        self.kind_group.buttonToggled.connect(lambda *_: self.run_search())
        self.results = QListWidget()
        self.results.currentItemChanged.connect(self._on_result_selected)
        self.people_status = QLabel("")
        self.people_status.setWordWrap(True)
        reload_btn = QPushButton("Reload from Fiona")
        reload_btn.clicked.connect(self.reload_people)
        left = QVBoxLayout()
        left.addWidget(self.search)
        left.addLayout(kind_row)
        left.addWidget(self.results, 1)
        left.addWidget(self.people_status)
        left.addWidget(reload_btn)
        left_w = QWidget()
        left_w.setLayout(left)

        # right: preview + details
        self.preview = QLabel("Select a person to preview their card", alignment=Qt.AlignCenter)
        self.show_print = QCheckBox("Show only what is printed")
        self.show_print.setToolTip("The cards are pre-printed: only the name, QR code and code are printed on them")
        self.show_print.setVisible(self.service.template.preprinted)
        self.show_print.toggled.connect(lambda _: self.prepared and self._show_card(self.prepared.card))
        self.preview.setMinimumSize(420, 420)
        self.preview.setStyleSheet("QLabel { background: #e5e7eb; border-radius: 8px; color: #4b5563; }")
        self.details = QFormLayout()
        # name on the card: editable, the preview follows as you type
        self.name_edit = QLineEdit(placeholderText="Name on the card", enabled=False)
        self.name_edit.textEdited.connect(lambda _: self._name_timer.start())
        self.name_edit.returnPressed.connect(self._apply_name)
        self._name_timer = QTimer(self, singleShot=True, interval=250, timeout=self._apply_name)
        self.name_reset = QPushButton("Use Fiona name", enabled=False)
        self.name_reset.setToolTip("Put the name from Fiona back on the card")
        self.name_reset.clicked.connect(self._reset_name)
        name_row = QHBoxLayout()
        name_row.addWidget(self.name_edit, 1)
        name_row.addWidget(self.name_reset)
        self.details.addRow("Name:", name_row)
        self.d_card, self.d_kind, self.d_org, self.d_role, self.d_badge, self.d_status, self.d_edition = (
            QLabel() for _ in range(7)
        )
        self.d_card.setStyleSheet("font-weight: bold;")
        rows = [("Card", self.d_card)] if self.service.template.layout == "artwork" else []
        for label, w in [*rows, ("Type", self.d_kind), ("Organisation", self.d_org),
                         ("Role", self.d_role), ("Badge", self.d_badge), ("Status", self.d_status),
                         ("Edition", self.d_edition)]:
            w.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.details.addRow(f"{label}:", w)
        self.warnings = QLabel("")
        self.warnings.setWordWrap(True)
        self.warnings.setStyleSheet("color: #b45309;")
        self.print_btn = QPushButton("Print card")
        self.print_btn.setEnabled(False)
        self.print_btn.setMinimumHeight(44)
        self.print_btn.setStyleSheet("QPushButton { font-size: 16px; font-weight: bold; }")
        self.print_btn.clicked.connect(self.print_current)
        right = QVBoxLayout()
        right.addWidget(self.preview, 1)
        right.addWidget(self.show_print, 0, Qt.AlignRight)
        right.addLayout(self.details)
        right.addWidget(self.warnings)
        right.addWidget(self.print_btn)
        right_w = QWidget()
        right_w.setLayout(right)

        split = QSplitter()
        split.addWidget(left_w)
        split.addWidget(right_w)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 3)

        root = QVBoxLayout()
        root.addLayout(printer_bar)
        root.addWidget(split, 1)
        central = QWidget()
        central.setLayout(root)
        self.setCentralWidget(central)

        print_action = QAction("Print", self, shortcut=QKeySequence.Print, triggered=self.print_current)
        focus_search = QAction("Search", self, shortcut=QKeySequence.Find, triggered=self._focus_search)
        self.addActions([print_action, focus_search])

        settings = self.menuBar().addMenu("Settings")
        self.connection_action = settings.addAction("Fiona connection…", self.open_connection)
        self.options_action = settings.addAction("Printer options…", self.open_options)

    # -- settings --

    def open_connection(self) -> None:
        dialog = ConnectionDialog(self._run, self)
        if dialog.exec() and dialog.client is not None:
            # The old client is left open: a request may still be using it.
            self.service.fiona = dialog.client
            self.statusBar().showMessage("Connected to Fiona", 10000)
            self.reload_people()

    def open_options(self) -> None:
        t, evolis = self.service.template, self.backends.evolis
        dialog = OptionsDialog(self.options, {
            "rotate_front_180": t.rotate_front_180,
            "rotate_back_180": t.rotate_back_180,
            "manual_duplex": self.service.manual_duplex,
            "manual_input": getattr(evolis, "manual_input", self.options.get("manual_input", "MANUAL")),
        }, self)
        if dialog.exec():
            self._apply_options()

    def _apply_options(self) -> None:
        self.service.template = apply_rotation(self.service.template, self.options)
        self.service.manual_duplex = self.options.get("manual_duplex", True)
        if self.backends.evolis is not None:
            self.backends.evolis.manual_input = self.options.get("manual_input", "MANUAL")
        if self.prepared is not None:
            self.service.rerender(self.prepared)
            self._show_card(self.prepared.card)
        self.refresh_printer_status()

    # -- helpers --

    def _run(self, fn: Callable[[], Any], done: Callable[[Any], None], failed: Callable[[str], None]) -> None:
        job = _Job(fn)
        self._jobs.add(job)

        def finish(cb, arg):
            self._jobs.discard(job)
            cb(arg)

        job.signals.done.connect(lambda r: finish(done, r))
        job.signals.failed.connect(lambda e: finish(failed, e))
        self.pool.start(job)

    def _focus_search(self) -> None:
        self.search.setFocus()
        self.search.selectAll()

    def _set_people_status(self, text: str, error: bool = False) -> None:
        self.people_status.setText(text)
        self.people_status.setStyleSheet("color: #b91c1c;" if error else "color: #4b5563;")

    # -- people --

    def reload_people(self) -> None:
        self._set_people_status("Loading people from Fiona…")
        idx, fiona = PeopleIndex(), self.service.fiona
        self._people_seq += 1
        seq = self._people_seq

        def done(loaded: PeopleIndex) -> None:
            if seq == self._people_seq:  # ignore lists from before a reload or a new connection
                self._people_loaded(loaded)

        def failed(err: str) -> None:
            if seq == self._people_seq:
                self._set_people_status(f"Could not load people: {err}", error=True)

        self._run(lambda: (idx.refresh(fiona), idx)[1], done, failed)

    def _people_loaded(self, idx: PeopleIndex) -> None:
        self.index = idx
        text = f"{len(idx)} people from {len(idx.sources)} lists · updated {idx.loaded_at:%H:%M}"
        if idx.errors:
            failed = ", ".join(s.name for s in idx.errors)
            self._set_people_status(f"{text}\nCould not load: {failed}", error=True)
        else:
            self._set_people_status(text)
        self.run_search()

    def run_search(self) -> None:
        kind = self.kind_group.checkedButton().property("kind") if self.kind_group.checkedButton() else None
        query = self.search.text()
        self.results.clear()
        if not query.strip():
            return
        for hit in self.index.search(query, kind=kind, limit=50):
            ref = hit.ref
            src = f" · {ref.source.name}" if ref.source else ""
            item = QListWidgetItem(f"{ref.name}\n{KIND_LABEL[ref.kind]}{src}")
            item.setData(Qt.UserRole, ref)
            self.results.addItem(item)

    def _open_first_result(self) -> None:
        if self.results.count():
            self.results.setCurrentRow(0)
            self.results.setFocus()

    def _on_result_selected(self, item: QListWidgetItem | None, _prev=None) -> None:
        if item is None:
            return
        ref: PersonRef = item.data(Qt.UserRole)
        self._prepare_seq += 1
        seq = self._prepare_seq
        self.prepared = None
        self.print_btn.setEnabled(False)
        self._name_timer.stop()
        self.name_edit.setEnabled(False)
        self.name_reset.setEnabled(False)
        self.name_edit.setText("")
        self.preview.setText(f"Loading {ref.name}…")
        self.warnings.setText("")

        def done(prepared: PreparedCard) -> None:
            if seq == self._prepare_seq:  # ignore results for an earlier selection
                self._show_prepared(prepared)

        def failed(err: str) -> None:
            if seq == self._prepare_seq:
                self.preview.setText(f"Could not load {ref.name}:\n{err}")

        self._run(lambda: self.service.prepare(ref), done, failed)

    def _show_prepared(self, prepared: PreparedCard) -> None:
        self.prepared = prepared
        h = prepared.holder
        self._name_timer.stop()
        self.name_edit.setText(prepared.card_holder.name)
        self.name_edit.setEnabled(True)
        self._show_name_state()
        design = prepared.card.design
        self.d_card.setText(f"{design.name} card" if design else "No design for this badge")
        self.d_kind.setText(KIND_LABEL[h.kind])
        self.d_org.setText(h.organisation or "—")
        self.d_role.setText(h.role or "—")
        self.d_badge.setText(h.badge_type or "—")
        self.d_status.setText(h.status or "—")
        self.d_edition.setText(h.edition or "—")
        self._show_card(prepared.card)
        self._update_warnings()
        self.print_btn.setEnabled(True)

    def _update_warnings(self) -> None:
        prepared = self.prepared
        if prepared is None:
            return
        h = prepared.holder
        t = self.service.template
        warnings = []
        if not prepared.card_holder.name:
            warnings.append("The card has no name.")
        if t.layout == "artwork" and prepared.card.design is None:
            warnings.append(f"No card design for badge type '{h.badge_type or 'none'}': add it to the template.")
        if t.uses_photo and not h.photo:
            warnings.append("No photo in Fiona.")
        elif t.uses_photo and prepared.photo_error:
            warnings.append(f"Photo could not be downloaded: {prepared.photo_error}")
        if t.show_qr and not h.qr_code:
            warnings.append("No QR code (QrCodeOnBadge) in Fiona.")
        if t.back_code_box and not h.ref_code:
            source = "voucher code" if h.kind is PersonKind.VOLUNTEER else "badge code"
            warnings.append(f"No {source} in Fiona for the code box.")
        if h.kind is PersonKind.ACCREDITATION:
            if not h.badges:
                warnings.append("No badge on this accreditation in Fiona.")
            elif not any((b.status or "").lower() == "approved" for b in h.badges):
                statuses = ", ".join(sorted({b.status or "?" for b in h.badges}))
                warnings.append(f"Badge not approved (status: {statuses}).")
        printed = self.service.log.printed(h.kind, h.id)
        if printed:
            warnings.append(f"Already printed {len(printed)}× (last {printed[-1].at[:16].replace('T', ' ')} UTC).")
        self.warnings.setText("\n".join(warnings))

    # -- name on the card --

    def _apply_name(self) -> None:
        """Re-render the card with the name in the field (called shortly after typing stops)."""
        self._name_timer.stop()
        prepared = self.prepared
        if prepared is None:
            return
        before = prepared.name_override
        self.service.set_name(prepared, self.name_edit.text())
        if prepared.name_override != before:
            self._show_card(prepared.card)
            self._update_warnings()
        self._show_name_state()

    def _reset_name(self) -> None:
        if self.prepared is not None:
            self.name_edit.setText(self.prepared.holder.name)
            self._apply_name()

    def _show_name_state(self) -> None:
        prepared = self.prepared
        edited = prepared is not None and prepared.name_override is not None
        self.name_reset.setEnabled(edited)
        self.name_edit.setToolTip(f"Edited. Fiona name: {prepared.holder.name}" if edited else "")
        self.name_edit.setStyleSheet("QLineEdit { background: #fef3c7; }" if edited else "")

    def _show_card(self, card: RenderedCard) -> None:
        printed = self.show_print.isChecked()
        front = card.print_front if printed and card.print_front is not None else card.front
        back = card.print_back if printed and card.print_back is not None else card.back
        pix = QPixmap.fromImage(ImageQt(_side_by_side(front, back).convert("RGBA")))
        self._card_pixmap = pix
        self._fit_preview()

    def _fit_preview(self) -> None:
        pix = getattr(self, "_card_pixmap", None)
        if pix is not None and self.prepared is not None:
            self.preview.setPixmap(pix.scaled(self.preview.size() * 0.95, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        super().resizeEvent(event)
        self._fit_preview()

    # -- printers --

    def reload_printers(self) -> None:
        current = self.printer_combo.currentText()

        def done(printers: list[tuple[Printer, PrinterInfo]]) -> None:
            self.printers = printers
            self.printer_combo.blockSignals(True)
            self.printer_combo.clear()
            for _, info in printers:
                label = info.display_name + ("" if info.online else " (offline)")
                self.printer_combo.addItem(label)
            idx = self.printer_combo.findText(current)
            self.printer_combo.setCurrentIndex(idx if idx >= 0 else 0)
            self.printer_combo.blockSignals(False)
            self.refresh_printer_status()

        self._run(self.backends.list, done, lambda e: self.printer_status.setText(f"Could not list printers: {e}"))

    def _cards_have_back(self) -> bool:
        t = self.service.template
        return t.layout == "artwork" and bool(t.back_qr_box or t.back_code_box)

    def _current_printer(self) -> tuple[Printer, PrinterInfo] | None:
        i = self.printer_combo.currentIndex()
        return self.printers[i] if 0 <= i < len(self.printers) else None

    def refresh_printer_status(self) -> None:
        cur = self._current_printer()
        if cur is None:
            self.printer_status.setText("No printer")
            return
        backend, info = cur

        def done(status) -> None:
            if self._current_printer() != cur:
                return
            parts = [status.message]
            if status.model:
                parts.append(status.model)
            if status.duplex is not None:
                parts.append("double-sided" if status.duplex else "single-sided only")
            if status.ribbon_remaining is not None:
                parts.append(f"ribbon {status.ribbon or ''} {status.ribbon_remaining} left".replace("  ", " "))
            parts += status.warnings
            if status.duplex is False and self._cards_have_back():
                parts.append("prints in two passes: turn each card over by hand"
                             if self.service.manual_duplex else "cannot print the back of these cards")
            cannot_do_back = status.duplex is False and self._cards_have_back() and not self.service.manual_duplex
            color = "#15803d" if status.ready and not cannot_do_back else "#b91c1c"
            self.printer_status.setText(" · ".join(parts))
            self.printer_status.setStyleSheet(f"color: {color};")

        self._run(lambda: backend.status(info.name), done, lambda e: self.printer_status.setText(f"Status error: {e}"))

    # -- printing --

    def print_current(self) -> None:
        prepared, cur = self.prepared, self._current_printer()
        if prepared is None or cur is None or not self.print_btn.isEnabled():
            return
        if self._name_timer.isActive():
            self._apply_name()  # print what was typed, even if the preview had not caught up
        h = prepared.card_holder
        previous = self.service.log.printed(h.kind, h.id)
        if previous:
            answer = QMessageBox.question(
                self, "Print again?", f"A card for {h.name} has already been printed {len(previous)}×.\nPrint another?"
            )
            if answer != QMessageBox.Yes:
                return
        backend, info = cur
        self.print_btn.setEnabled(False)
        self.print_btn.setText("Printing…")
        self.name_edit.setEnabled(False)  # the card must not change while it is being sent
        self.options_action.setEnabled(False)

        def done_ui() -> None:
            self.print_btn.setText("Print card")
            self.print_btn.setEnabled(self.prepared is prepared)
            self.name_edit.setEnabled(self.prepared is not None)
            self.options_action.setEnabled(True)
            self.refresh_printer_status()

        def finish(result) -> None:
            done_ui()
            if result.ok:
                self.statusBar().showMessage(f"{h.name}: {result.message}", 10000)
                if self.prepared is prepared:
                    self._show_prepared(prepared)  # refresh "already printed" note
                self._focus_search()
            else:
                QMessageBox.warning(self, "Print failed", f"{h.name}: {result.message}")

        def failed(err: str) -> None:
            done_ui()
            QMessageBox.warning(self, "Print failed", err)

        def planned(two_passes: bool) -> None:
            if not two_passes:
                self._run(lambda: self.service.print(prepared, backend, info.name), finish, failed)
                return
            self.print_btn.setText("Printing front…")
            self._run(lambda: self.service.print_first_pass(prepared, backend, info.name), front_done, failed)

        def front_done(result) -> None:
            if not result.ok:
                finish(result)
                return
            ask_for_back()

        def ask_for_back(error: str | None = None) -> None:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Warning if error else QMessageBox.Information)
            box.setWindowTitle("Turn the card over")
            intro = (f"The back was not printed: {error}\n\nPut the card back in and try again, or give up."
                     if error else f"The front of {h.name}'s card is printed. Now print the back on the same card.")
            box.setText(intro)
            box.setInformativeText(
                "1. Take the card from the printer's output tray.\n"
                "2. Turn it over, so the printed front faces down. Turn it the same way every time.\n"
                "3. Feed it into the printer card by card (manual feed).\n"
                "4. Press Print back. If the printer is already waiting for a card, insert it then."
            )
            back_btn = box.addButton("Print back", QMessageBox.AcceptRole)
            box.addButton("Give up on this card", QMessageBox.RejectRole)
            box.setDefaultButton(back_btn)
            box.exec()
            if box.clickedButton() is not back_btn:
                self.service.abandon_second_pass(prepared, info.name, error or "cancelled")
                done_ui()
                self.statusBar().showMessage(f"{h.name}: front printed, back not printed", 10000)
                return
            self.print_btn.setText("Printing back…")
            self._run(lambda: self.service.print_second_pass(prepared, backend, info.name), back_done,
                      lambda err: ask_for_back(err))

        def back_done(result) -> None:
            if result.ok:
                finish(result)
            else:
                ask_for_back(result.message)

        self._run(lambda: self.service.needs_two_passes(prepared, backend, info.name), planned, failed)


def _side_by_side(front: Image.Image, back: Image.Image | None) -> Image.Image:
    """Front and back next to each other, bottoms aligned, with a thin edge so white cards stand out."""
    faces = [front] + ([back] if back is not None else [])
    gap = 60
    w = sum(f.width for f in faces) + gap * (len(faces) - 1)
    h = max(f.height for f in faces)
    out = Image.new("RGBA", (w + 4, h + 4), (0, 0, 0, 0))
    x = 2
    for f in faces:
        y = 2 + (h - f.height) // 2
        out.paste((156, 163, 175, 255), (x - 2, y - 2, x + f.width + 2, y + f.height + 2))
        out.paste(f.convert("RGBA"), (x, y))
        x += f.width + gap
    return out


# -- entry point -------------------------------------------------------------------

DEFAULT_TEMPLATE = "tiff2027"


def load_template(options: Options | None = None) -> CardTemplate:
    """$CARDPRINT_TEMPLATE, else template.json in the app data folder, else the bundled TIFF 2027 template.

    The rotation chosen in Printer options (or CARDPRINT_ROTATE_FRONT_180 / _BACK_180 in .env)
    overrides the template, so a side that prints upside down can be fixed on the printing PC.
    """
    path = os.environ.get("CARDPRINT_TEMPLATE") or str(data_dir() / "template.json")
    t = CardTemplate.load(path) if Path(path).is_file() else CardTemplate.bundled(DEFAULT_TEMPLATE)
    return apply_rotation(t, options or Options())


def apply_rotation(t: CardTemplate, options: Options) -> CardTemplate:
    return replace(t, rotate_front_180=options.get("rotate_front_180", t.rotate_front_180),
                   rotate_back_180=options.get("rotate_back_180", t.rotate_back_180))


def _version() -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("cardprint")
    except PackageNotFoundError:
        return "unknown"


def _setup_logging() -> Path:
    """Log to cardprint.log in the app data folder, and show unexpected errors instead of dying silently."""
    log_path = data_dir() / "cardprint.log"
    logging.basicConfig(filename=log_path, level=logging.INFO, encoding="utf-8",
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per request is too much

    def excepthook(exc_type, exc, tb):
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        logging.getLogger("cardprint").error("Unhandled error:\n%s", text)
        if QApplication.instance() is not None:
            QMessageBox.critical(None, "Card printing: unexpected error",
                                 f"{exc_type.__name__}: {exc}\n\nDetails are in {log_path}")

    sys.excepthook = excepthook
    return log_path


def main(argv: list[str] | None = None) -> int:
    argv = list(argv if argv is not None else sys.argv)
    if "--version" in argv[1:]:
        print(_version())
        return 0
    if "--self-test" in argv[1:]:
        i = argv.index("--self-test")
        report = argv[i + 1] if i + 1 < len(argv) else "self-test.json"
        from .selftest import run

        return run(report)

    _setup_logging()
    logging.getLogger("cardprint").info("Starting cardprint %s", _version())
    app = QApplication(argv)
    app.setApplicationName("Card printing")
    app.setApplicationVersion(_version())

    startup_error = None
    needs_setup = False
    load_env_file()  # before the options, which .env can also set
    options = Options()
    try:
        fiona = connect()
    except NotConfigured:
        needs_setup = True
        startup_error = "Not connected to Fiona. Choose Settings > Fiona connection and paste your setup code."
        fiona = FionaClient("https://invalid.local/api", "")
    except Exception as e:
        startup_error = f"Fiona is not configured: {e}"
        fiona = FionaClient("https://invalid.local/api", "")

    try:
        template = load_template(options)
    except Exception as e:
        QMessageBox.warning(None, "Template", f"Could not load card template, using the default.\n{e}")
        template = CardTemplate()

    service = CardService(fiona, template, PrintLog(),
                          manual_duplex=options.get("manual_duplex", True))
    window = MainWindow(service, Backends(data_dir() / "printed", options), startup_error, options)
    window.show()
    if needs_setup:
        QTimer.singleShot(0, window.open_connection)
    code = app.exec()
    service.fiona.close()
    return code


if __name__ == "__main__":
    sys.exit(main())
