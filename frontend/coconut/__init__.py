"""Coconut: a window around the IHU emulator."""
from pathlib import Path
import sys

VERSION = "0.1.0"
# The Windows installer comes with its own Linux system, see linux.py
INSTALLED = getattr(sys, "frozen", False)
ROOT = Path(sys._MEIPASS) if INSTALLED else \
    Path(__file__).resolve().parents[2]
# Where to look for dumps, and to put disks made from them
FIRMWARE = Path.home() / "Coconut" if INSTALLED else ROOT / "firmware"
