"""Printer options chosen in the app, kept in options.json in the app data folder.

Environment variables (and .env) with the same meaning take precedence.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

# option -> (environment variable, {environment value: option value})
_BOOL = {"0": False, "1": True}
OPTIONS: dict[str, tuple[str, dict[str, Any]]] = {
    "rotate_front_180": ("CARDPRINT_ROTATE_FRONT_180", _BOOL),
    "rotate_back_180": ("CARDPRINT_ROTATE_BACK_180", _BOOL),
    "manual_duplex": ("CARDPRINT_MANUAL_DUPLEX", _BOOL),
    "manual_input": ("CARDPRINT_EVOLIS_MANUAL_INPUT", {"MANUAL": "MANUAL", "FEEDER": "FEEDER"}),
}


class Options:
    def __init__(self, path: str | Path | None = None):
        if path is None:
            from .service import data_dir

            path = data_dir() / "options.json"
        self.path = Path(path)
        self._saved: dict[str, Any] = {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self._saved = {k: v for k, v in data.items() if k in OPTIONS and v in OPTIONS[k][1].values()}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError, TypeError) as e:
            logging.getLogger(__name__).warning("Ignoring unreadable %s: %s", self.path, e)

    @staticmethod
    def from_env(name: str) -> Any:
        """The value set by the environment or .env, or None."""
        variable, values = OPTIONS[name]
        return values.get(os.environ.get(variable, "").strip().upper())

    def get(self, name: str, default: Any) -> Any:
        value = self.from_env(name)
        return self._saved.get(name, default) if value is None else value

    def save(self, changes: dict[str, Any]) -> None:
        saved = {**self._saved, **changes}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(saved, indent=2), encoding="utf-8")
        tmp.replace(self.path)
        self._saved = saved
