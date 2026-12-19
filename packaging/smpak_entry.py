"""Entry point for the frozen (PyInstaller) app."""
import sys

from smpak.gui import main

if __name__ == "__main__":
    sys.exit(main())
