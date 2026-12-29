"""Setup and settings dialogs."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from . import credentials
from .connection import connect_with
from .fiona import FionaClient
from .options import Options
from .secrets import SecretsError, configured_by_environment
from .setup_code import decode

Runner = Callable[[Callable[[], Any], Callable[[Any], None], Callable[[str], None]], None]


class ConnectionDialog(QDialog):
    """Asks for a setup code, checks it against Infisical and Fiona, then saves it.

    ``run`` runs a function in the background (``MainWindow._run``). After the dialog
    is accepted, ``client`` is the new Fiona client.
    """

    def __init__(self, run: Runner, parent: QWidget | None = None):
        super().__init__(parent)
        self._run = run
        self._cancelled = False
        self.client: FionaClient | None = None
        self.setWindowTitle("Fiona connection")
        self.setMinimumWidth(480)

        intro = QLabel("Paste the setup code you were given for this computer. "
                       "You only need to do this once.", wordWrap=True)
        self.code = QLineEdit(placeholderText="CARDPRINT1-…", echoMode=QLineEdit.Password)
        self.code.setAccessibleName("Setup code")
        self.status = QLabel("", wordWrap=True)
        self.status.setTextFormat(Qt.PlainText)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.connect_btn = self.buttons.addButton("Connect", QDialogButtonBox.AcceptRole)
        self.buttons.accepted.connect(self._connect)
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        for w in (intro, self.code, self.status, self.buttons):
            layout.addWidget(w)
        # Once in the dialog, or Qt makes Cancel the default and Enter would close it.
        self.buttons.button(QDialogButtonBox.Cancel).setAutoDefault(False)
        self.connect_btn.setDefault(True)

        if configured_by_environment():
            self.code.setEnabled(False)
            self.connect_btn.setEnabled(False)
            self._say("This computer gets its connection from a .env file or environment variables. "
                      "To use a setup code instead, remove those settings and restart the app.")

    def _say(self, text: str, error: bool = False) -> None:
        self.status.setText(text)
        self.status.setStyleSheet("color: #b91c1c;" if error else "")

    def _busy(self, busy: bool) -> None:
        self.code.setEnabled(not busy)
        self.connect_btn.setEnabled(not busy)

    def _connect(self) -> None:
        try:
            settings = decode(self.code.text())
        except SecretsError as e:
            self._say(str(e), error=True)
            return
        self._busy(True)
        self._say("Checking the connection…")

        def done(client: FionaClient) -> None:
            if self._cancelled:
                client.close()
                return
            try:
                credentials.save(settings)
            except SecretsError as e:
                client.close()
                failed(str(e))
                return
            self.client = client
            self.accept()

        def failed(error: str) -> None:
            if not self._cancelled:
                self._busy(False)
                self._say(error, error=True)

        self._run(lambda: connect_with(settings), done, failed)

    def reject(self) -> None:
        self._cancelled = True  # a check that is still running must not save anything
        super().reject()


class OptionsDialog(QDialog):
    """Printer options. ``current`` holds the values in use now."""

    def __init__(self, options: Options, current: dict[str, Any], parent: QWidget | None = None):
        super().__init__(parent)
        self.options = options
        self.current = current
        self.setWindowTitle("Printer options")

        self.front = QCheckBox("Turn the front 180°")
        self.back = QCheckBox("Turn the back 180°")
        self.two_pass = QCheckBox("Print double-sided cards in two passes")
        self.two_pass.setToolTip("For printers without a flip module. You turn each card over by hand.")
        self.feed = QComboBox()
        self.feed.addItem("Manual feed, card by card", "MANUAL")
        self.feed.addItem("Card feeder", "FEEDER")
        self.front.setChecked(current["rotate_front_180"])
        self.back.setChecked(current["rotate_back_180"])
        self.two_pass.setChecked(current["manual_duplex"])
        self.feed.setCurrentIndex(max(0, self.feed.findData(current["manual_input"])))

        form = QFormLayout()
        form.addRow("If a side prints upside down:", self.front)
        form.addRow("", self.back)
        form.addRow("Single-sided printers:", self.two_pass)
        form.addRow("Take the card for the back from:", self.feed)
        layout = QVBoxLayout(self)
        layout.addLayout(form)

        fixed = False
        for name, widget in self._widgets().items():
            if options.from_env(name) is not None:
                widget.setEnabled(False)
                fixed = True
        if fixed:
            layout.addWidget(QLabel("Greyed-out options are set in .env or the environment.", wordWrap=True))
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _widgets(self) -> dict[str, QWidget]:
        return {"rotate_front_180": self.front, "rotate_back_180": self.back,
                "manual_duplex": self.two_pass, "manual_input": self.feed}

    def _save(self) -> None:
        values = {name: w.currentData() if isinstance(w, QComboBox) else w.isChecked()
                  for name, w in self._widgets().items()}
        # Only what was changed: the rest keeps following the template.
        changes = {k: v for k, v in values.items() if v != self.current[k]}
        try:
            if changes:
                self.options.save(changes)
        except OSError as e:
            QMessageBox.warning(self, "Printer options", f"Could not save the options: {e}")
            return
        self.accept()
