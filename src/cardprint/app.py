"""Desktop app: search Fiona, preview the card, print it."""

from __future__ import annotations

import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PIL.ImageQt import ImageQt
from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QAction, QKeySequence, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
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
from .fiona import FionaClient, PeopleIndex, PersonKind, PersonRef
from .printer import FolderPrinter, Printer, PrinterError, PrinterInfo
from .secrets import load_secrets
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

    def __init__(self, folder: Path):
        self.folder = FolderPrinter(folder)
        self.evolis: Printer | None = None
        self.evolis_error: str | None = None
        try:
            from .printer.evolis_backend import EvolisPrinter

            self.evolis = EvolisPrinter(
                open_mode=os.environ.get("CARDPRINT_EVOLIS_OPEN_MODE", "AUTO"),
                ribbon=os.environ.get("CARDPRINT_EVOLIS_RIBBON") or None,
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
    def __init__(self, service: CardService, backends: Backends, startup_error: str | None = None):
        super().__init__()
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
        self.preview.setMinimumSize(420, 420)
        self.preview.setStyleSheet("QLabel { background: #e5e7eb; border-radius: 8px; color: #4b5563; }")
        self.details = QFormLayout()
        self.d_name, self.d_kind, self.d_org, self.d_role, self.d_badge, self.d_status, self.d_edition = (
            QLabel() for _ in range(7)
        )
        for label, w in [("Name", self.d_name), ("Type", self.d_kind), ("Organisation", self.d_org),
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
        idx = PeopleIndex()
        self._run(lambda: (idx.refresh(self.service.fiona), idx)[1], self._people_loaded,
                  lambda e: self._set_people_status(f"Could not load people: {e}", error=True))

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
        self.d_name.setText(h.name or "—")
        self.d_kind.setText(KIND_LABEL[h.kind])
        self.d_org.setText(h.organisation or "—")
        self.d_role.setText(h.role or "—")
        self.d_badge.setText(h.badge_type or "—")
        self.d_status.setText(h.status or "—")
        self.d_edition.setText(h.edition or "—")
        self._show_card(prepared.card)

        warnings = []
        if not h.photo:
            warnings.append("No photo in Fiona.")
        elif prepared.photo_error:
            warnings.append(f"Photo could not be downloaded: {prepared.photo_error}")
        if not h.qr_code:
            warnings.append("No QR code / badge code in Fiona.")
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
        self.print_btn.setEnabled(True)

    def _show_card(self, card: RenderedCard) -> None:
        pix = QPixmap.fromImage(ImageQt(card.front.convert("RGBA")))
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
            if status.ribbon_remaining is not None:
                parts.append(f"ribbon {status.ribbon or ''} {status.ribbon_remaining} left".replace("  ", " "))
            parts += status.warnings
            color = "#15803d" if status.ready else "#b91c1c"
            self.printer_status.setText(" · ".join(parts))
            self.printer_status.setStyleSheet(f"color: {color};")

        self._run(lambda: backend.status(info.name), done, lambda e: self.printer_status.setText(f"Status error: {e}"))

    # -- printing --

    def print_current(self) -> None:
        prepared, cur = self.prepared, self._current_printer()
        if prepared is None or cur is None or not self.print_btn.isEnabled():
            return
        h = prepared.holder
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

        def finish(result) -> None:
            self.print_btn.setText("Print card")
            self.print_btn.setEnabled(self.prepared is prepared)
            if result.ok:
                self.statusBar().showMessage(f"{h.name}: {result.message}", 10000)
                if self.prepared is prepared:
                    self._show_prepared(prepared)  # refresh "already printed" note
                self._focus_search()
            else:
                QMessageBox.warning(self, "Print failed", f"{h.name}: {result.message}")
            self.refresh_printer_status()

        def failed(err: str) -> None:
            self.print_btn.setText("Print card")
            self.print_btn.setEnabled(True)
            QMessageBox.warning(self, "Print failed", err)

        self._run(lambda: self.service.print(prepared, backend, info.name), finish, failed)


# -- entry point -------------------------------------------------------------------


def load_template() -> CardTemplate:
    path = os.environ.get("CARDPRINT_TEMPLATE") or str(data_dir() / "template.json")
    return CardTemplate.load(path) if Path(path).is_file() else CardTemplate()


def main(argv: list[str] | None = None) -> int:
    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName("Card printing")

    startup_error = None
    fiona: FionaClient | None = None
    try:
        secrets = load_secrets()
        try:
            fiona = FionaClient(secrets.require("FIONA_XAPI_URL"), secrets.require("FIONA_XAPI_KEY"))
        finally:
            secrets.close()
    except Exception as e:
        startup_error = f"Fiona is not configured: {e}"
        fiona = FionaClient("https://invalid.local/api", "")

    try:
        template = load_template()
    except Exception as e:
        QMessageBox.warning(None, "Template", f"Could not load card template, using the default.\n{e}")
        template = CardTemplate()

    service = CardService(fiona, template, PrintLog())
    window = MainWindow(service, Backends(data_dir() / "printed"), startup_error)
    window.show()
    code = app.exec()
    fiona.close()
    return code


if __name__ == "__main__":
    sys.exit(main())
