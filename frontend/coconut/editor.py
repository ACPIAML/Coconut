"""Choosing the dump of a chip or disk, and the emulator's own settings."""
from pathlib import Path
import subprocess
import sys

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QGridLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QVBoxLayout, QWidget)

from . import FIRMWARE, engine, images, machines

BROWSE = object()


def safe_identify(path):
    """Return (Info or None, problem)"""
    try:
        return images.identify(path), ""
    except images.ImageError as error:
        return None, str(error)


class FileChoice(QComboBox):
    """Lists the dumps that were found, and lets the user look for others"""
    picked = Signal()

    def __init__(self, empty):
        super().__init__()
        self.addItem(empty, "")
        self.addItem("Browse…", BROWSE)
        self.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(24)
        self.last = 0
        self.activated.connect(self.on_activated)

    def wheelEvent(self, event):
        event.ignore()          # Scroll the page, do not change the file

    def path(self):
        value = self.currentData()
        return value if isinstance(value, str) else ""

    def add(self, path):
        for i in range(self.count()):
            value = self.itemData(i)
            if isinstance(value, str) and value and \
                    Path(value) == Path(path):
                return i
        i = self.count() - 1
        self.insertItem(i, Path(path).name, str(path))
        self.setItemData(i, str(path), Qt.ItemDataRole.ToolTipRole)
        return i

    def choose(self, path):
        self.last = self.add(path) if path else 0
        self.setCurrentIndex(self.last)
        self.setToolTip(self.path())
        self.picked.emit()

    def on_activated(self, index):
        if self.itemData(index) is not BROWSE:
            self.choose(self.itemData(index))
            return
        self.browse()

    def browse(self):
        self.setCurrentIndex(self.last)
        start = self.path() or str(FIRMWARE)
        path, _ = QFileDialog.getOpenFileName(self, "Choose a dump", start)
        if path:
            self.choose(str(Path(path)))


class SlotEditor(QWidget):
    """One storage chip or disk"""
    changed = Signal()

    def __init__(self, slot, saved):
        super().__init__()
        self.slot = slot
        self.found_parts = []
        self.parts = {}
        self.table = []
        self.warning = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.file = FileChoice("Choose a file" if slot.get("required")
                               else "None")
        self.file.setAccessibleName(slot["name"])
        row = QHBoxLayout()
        row.addWidget(self.file, 1)
        browse = QPushButton("Browse…")
        browse.clicked.connect(self.file.browse)
        row.addWidget(browse)
        layout.addLayout(row)
        self.detail = QLabel(wordWrap=True)
        layout.addWidget(self.detail)
        self.more = QPushButton("Replace partitions…", objectName="flat",
                                checkable=True)
        self.more.setToolTip("Use separate partition dumps, such as "
                             "SD2.img.000")
        layout.addWidget(self.more, 0, Qt.AlignmentFlag.AlignLeft)
        self.panel = QWidget()
        self.grid = QGridLayout(self.panel)
        self.grid.setContentsMargins(12, 0, 0, 6)
        self.grid.setColumnStretch(1, 1)
        layout.addWidget(self.panel)
        self.part_problem = QLabel(objectName="warn", wordWrap=True)
        layout.addWidget(self.part_problem)
        self.more.toggled.connect(self.panel.setVisible)
        for number, name in slot.get("partitions", {}).items():
            choice = FileChoice("From the dump above")
            choice.setAccessibleName(f"{slot['name']}, {name}")
            choice.choose(saved.get("partitions", {}).get(number, ""))
            choice.picked.connect(self.refresh)
            row = self.grid.rowCount()
            self.grid.addWidget(QLabel(name), row, 0)
            self.grid.addWidget(choice, row, 1)
            self.parts[number] = choice
        self.more.setChecked(any(c.path() for c in self.parts.values()))
        self.panel.setVisible(self.more.isChecked())
        self.file.choose(saved.get("path", ""))
        self.file.picked.connect(self.refresh)
        self.refresh()

    def offer(self, found, choose=True):
        """Add dumps to choose from, and take the best if nothing is chosen"""
        for path, info in found.get(self.slot["kind"], []):
            self.file.add(path)
        if choose and not self.file.path() and found.get(self.slot["kind"]):
            self.file.choose(found[self.slot["kind"]][0][0])
        self.found_parts += found.get("partition", [])
        self.refresh()

    def refresh(self):
        path = self.file.path()
        info, problem = safe_identify(path) if path else (None, "")
        warn = True
        if problem:
            text = problem
        elif not path:
            text, warn = self.slot.get("missing", ""), False
        elif not machines.slot_accepts(self.slot, info):
            text = f"Not a dump of the {self.slot['name']}"
        elif info.problem:
            text = info.problem
        else:
            text, warn = f"{images.size_text(info.size)}. {info.detail}", False
            wanted = self.slot.get("size")
            if wanted and info.size != wanted:
                text = (f"{images.size_text(info.size)} instead of "
                        f"{images.size_text(wanted)}")
                warn = True
        self.detail.setText(text)
        self.detail.setObjectName("warn" if warn else "soft")
        self.detail.style().polish(self.detail)
        self.table = info.partitions if info else []
        self.more.setVisible(bool(self.parts and self.table))
        self.panel.setVisible(self.more.isVisibleTo(self) and
                              self.more.isChecked())
        problems = []
        sizes = {str(p.number): p.bytes for p in self.table}
        for number, choice in self.parts.items():
            for file, part in self.found_parts:
                if part.size == sizes.get(number):
                    choice.add(file)
            if choice.path():
                part, problem = safe_identify(choice.path())
                if part and part.size > sizes.get(number, part.size):
                    problem = "too large for this partition"
                elif part and part.problem:
                    problem = part.problem
                elif not part or part.kind != "partition":
                    problem = problem or "not a dump of one partition"
                if problem:
                    problems.append(
                        f"{Path(choice.path()).name}: {problem}")
        self.part_problem.setText("\n".join(problems))
        self.part_problem.setVisible(bool(problems))
        self.warning = bool(problems or warn)
        self.changed.emit()

    def result(self):
        if not self.file.path():
            return None
        parts = {n: c.path() for n, c in self.parts.items() if c.path()}
        return {"path": self.file.path(),
                **({"partitions": parts} if parts and self.table else {})}


def distributions():
    try:
        done = subprocess.run(
            ["wsl.exe", "-l", "-q"], capture_output=True, timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        names = done.stdout.decode("utf-16-le", "replace").split("\n")
        return [n.strip() for n in names if n.strip()] \
            if not done.returncode else []
    except (OSError, subprocess.TimeoutExpired):
        return []


class EmulatorSettings(QDialog):
    """Where QEMU is, the same for all machines"""

    def __init__(self, settings, parent):
        super().__init__(parent)
        self.setWindowTitle("Emulator settings")
        self.setMinimumWidth(480)
        grid = QGridLayout(self)
        grid.setContentsMargins(20, 18, 20, 16)
        grid.setSpacing(10)
        self.wsl = self.engine = None
        if sys.platform == "win32":
            self.engine = QComboBox()
            self.engine.addItem("Windows", "windows")
            self.engine.addItem("WSL", "wsl")
            self.engine.setCurrentIndex(0 if engine.native(settings) else 1)
            grid.addWidget(QLabel("Run QEMU in"), 0, 0)
            grid.addWidget(self.engine, 0, 1)
            self.wsl = QComboBox()
            self.wsl.addItem("Default", "")
            for name in distributions():
                self.wsl.addItem(name, name)
            self.wsl.setCurrentIndex(
                max(0, self.wsl.findData(settings.get("wsl", ""))))
            grid.addWidget(QLabel("WSL distribution"), 1, 0)
            grid.addWidget(self.wsl, 1, 1)
        self.build = QLineEdit(settings.get("build", ""))
        self.build.setPlaceholderText("~/.cache/coconut/build")
        grid.addWidget(QLabel("QEMU build folder"), 2, 0)
        grid.addWidget(self.build, 2, 1)
        if self.engine:
            self.engine.currentIndexChanged.connect(self.show_fields)
            self.show_fields()
        buttons = QDialogButtonBox()
        save = QPushButton("Save", objectName="primary")
        buttons.addButton(save, QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton(QPushButton("Cancel"),
                          QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        grid.addWidget(buttons, 3, 0, 1, 2)

    def show_fields(self):
        """Only QEMU in WSL has a choice of places"""
        for field in (self.wsl, self.build):
            field.setEnabled(self.engine.currentData() == "wsl")

    def result_settings(self):
        result = {"build": self.build.text().strip()}
        if self.engine:
            result["wsl"] = self.wsl.currentData()
            # Not kept if it is the usual one, so that a new build is used
            choice = self.engine.currentData()
            usual = "windows" if engine.native({}) else "wsl"
            result["engine"] = "" if choice == usual else choice
        return result
