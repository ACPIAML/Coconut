"""Draws the program's icon: icon.py OUTPUT.ico"""
import os
from pathlib import Path
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "frontend"))

from PySide6.QtWidgets import QApplication

from coconut import style

app = QApplication([])
output = Path(sys.argv[1])
output.parent.mkdir(parents=True, exist_ok=True)
if not style.icon("coconut").pixmap(256, 256).save(str(output), "ICO"):
    sys.exit(f"{output} was not written")
