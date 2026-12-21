"""Entry point for the packaged app (PyInstaller)."""

import sys

from cardprint.app import main

if __name__ == "__main__":
    sys.exit(main())
