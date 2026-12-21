"""A stand-in for the Evolis SDK's ``evolis`` module, matching the documented API."""

from __future__ import annotations

from enum import Enum
from types import SimpleNamespace

from PIL import Image


class OpenMode(Enum):
    AUTO = 0
    DIRECT = 1
    SUPERVISED = 2


class CardFace(Enum):
    FRONT = 0
    BACK = 1


class RibbonType(Enum):
    YMCKO = 0
    KBLACK = 100


class ReturnCode(Enum):
    OK = 0
    ENEEDACTION = -8
    PRINT_NEEDACTION = -21
    PRINT_EMECHANICAL = -22
    PRINT_EDATA = -20


class SettingKey(Enum):
    Duplex = 19
    GDuplexType = 40
    GInputTray = 44


class _Major(Enum):
    OFF = 0
    READY = 1
    WARNING = 2
    ERROR = 3


class _Minor(Enum):
    PRINTER_READY = 0
    DEF_COVER_OPEN = 1


class State:
    Major = _Major
    Minor = _Minor

    def __init__(self, major, minor=None):
        self.major, self.minor = major, minor


class _Flag(Enum):
    WAR_FEEDER_EMPTY = 1
    INF_FEEDER_NEAR_EMPTY = 2
    CFG_BEZEL = 3


class Printer:
    """Configurable simulated printer shared by all connections."""

    def __init__(self):
        self.state = State(_Major.READY, _Minor.PRINTER_READY)
        self.flags: list[_Flag] = []
        self.print_rc = ReturnCode.OK
        self.ribbon = SimpleNamespace(description="YMCKO", remaining=180, capacity=200)
        self.jobs: list[dict] = []
        self.opened_with: list[tuple[str, OpenMode]] = []
        self.closed = 0
        self.cleared_mechanical = 0
        self.info = SimpleNamespace(modelName="Primacy 2", fwVersion="1.0", serialNumber="S1", hasFlip=True,
                                    isRetransfer=False)
        self.accept_duplex = True


PRINTER = Printer()


class Connection:
    def __init__(self, name, mode=OpenMode.AUTO):
        PRINTER.opened_with.append((name, mode))

    def get_state(self):
        return PRINTER.state

    def get_status(self):
        flags = list(PRINTER.flags)
        return SimpleNamespace(active_flags=lambda: flags)

    def get_info(self):
        return PRINTER.info

    def get_ribbon_info(self):
        return PRINTER.ribbon

    def clear_mechanical_errors(self):
        PRINTER.cleared_mechanical += 1
        return True

    def close(self):
        PRINTER.closed += 1


class PrintSession:
    def __init__(self, connection, ribbon=None):
        self.images: dict[CardFace, tuple[int, int]] = {}
        self.settings: dict[SettingKey, str] = {}
        self.ribbon = ribbon

    def set_image(self, face, path):
        with Image.open(path) as img:
            self.images[face] = (img.format, img.size)
        return True

    def set_setting(self, key, value):
        if key is SettingKey.Duplex and not PRINTER.accept_duplex:
            return False
        self.settings[key] = value
        return True

    def get_setting(self, key):
        return self.settings.get(key)

    def get_last_error(self):
        return ReturnCode.PRINT_EDATA

    def print(self, timeout=None):
        PRINTER.jobs.append({"images": dict(self.images), "ribbon": self.ribbon, "settings": dict(self.settings),
                             "timeout": timeout})
        return PRINTER.print_rc


class Evolis:
    devices = [
        SimpleNamespace(name="Evolis Primacy 2", displayName="Evolis Primacy 2 (USB)",
                        model=SimpleNamespace(name="Primacy_2"), isOnline=True),
    ]

    @staticmethod
    def get_devices():
        return Evolis.devices


def reset():
    global PRINTER
    PRINTER = Printer()
    return PRINTER
