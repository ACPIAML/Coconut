"""The first start: a few settings, and how to dump the car."""
import subprocess
import sys

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QHBoxLayout,
                               QLabel, QPushButton, QStackedWidget,
                               QVBoxLayout, QWidget)

from . import INSTALLED, engine, machines, style
from .editor import EmulatorSettings, distributions
from .guide import Picture, words
from .task import Task
from .wizard import Card, Choice, Page

BUILD_GUIDE = ("https://github.com/ACPIAML/Coconut/blob/main/docs/usage.md"
               "#build-it-yourself")


def find_qemu(settings):
    """The builds of QEMU on this PC: [(title, settings that choose it)].
    Takes some seconds if WSL is not running yet"""
    found = []
    script = ('p=$1; case "$p" in "~/"*) p=$HOME/${p#??};; esac; '
              'test -x "$p/qemu-system-arm"')
    build = settings.get("build") or "~/.cache/coconut/build"
    if not engine.WINDOWS:
        done = subprocess.run(["sh", "-c", script, "sh", build])
        return [] if done.returncode else [("Installed", {})]
    if (engine.FOLDER / "qemu-system-arm.exe").is_file():
        found.append(("Windows", {"engine": "windows"}))
    for name in distributions():
        try:
            done = subprocess.run(
                ["wsl.exe", "-d", name, "--exec", "sh", "-c", script, "sh",
                 build], capture_output=True, timeout=30,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired):
            continue
        if not done.returncode:
            found.append((f"WSL ({name})", {"engine": "wsl", "wsl": name}))
    return found


class HelloPage(QWidget):
    def __init__(self, go_on):
        super().__init__()
        column = QVBoxLayout(self)
        column.setSpacing(28)
        column.addStretch()
        logo = QLabel()
        logo.setPixmap(style.drawing(
            "coconut", 160, self.devicePixelRatioF()))
        logo.setAccessibleName("Coconut")
        column.addWidget(logo, 0, Qt.AlignmentFlag.AlignCenter)
        self.start = QPushButton("Get started", objectName="primary")
        self.start.setMinimumSize(150, 38)
        self.start.clicked.connect(go_on)
        column.addWidget(self.start, 0, Qt.AlignmentFlag.AlignCenter)
        column.addStretch()

    def shown(self):
        self.start.setFocus()


class SettingsPage(Page):
    def __init__(self, dialog, change_appearance):
        super().__init__(dialog, "Settings", "Settings")
        self.library = dialog.library
        self.task = None
        card = Card()
        card.column.setSpacing(14)
        self.appearance = QComboBox()
        for name, title in style.NAMES.items():
            self.appearance.addItem(title, name)
        self.appearance.setCurrentIndex(
            self.appearance.findData(style.chosen))
        self.appearance.currentIndexChanged.connect(
            lambda _: change_appearance(self.appearance.currentData()))
        self.row(card, "Appearance", self.appearance)
        self.qemu = QComboBox()
        self.problem = words("", "soft")
        self.buttons = QWidget()
        if not INSTALLED:               # Else its QEMU is part of it
            self.row(card, "QEMU", self.qemu)
            card.column.addWidget(self.problem)
            row = QHBoxLayout(self.buttons)
            row.setContentsMargins(0, 0, 0, 0)
            for title, action in (
                    ("How to build it", lambda: QDesktopServices.openUrl(
                        QUrl(BUILD_GUIDE))),
                    ("Search again", self.search),
                    ("Other place…", self.choose_place)):
                button = QPushButton(title)
                button.clicked.connect(action)
                row.addWidget(button)
            row.addStretch()
            card.column.addWidget(self.buttons)
            self.qemu.activated.connect(self.store)
        self.column.addWidget(card)
        self.finish()

    @staticmethod
    def row(card, name, widget):
        row = QHBoxLayout()
        row.addWidget(words(name, "section"), 1)
        widget.setFixedWidth(230)
        widget.setAccessibleName(name)
        row.addWidget(widget)
        card.column.addLayout(row)

    def shown(self):
        if not INSTALLED and not self.task and not self.qemu.count():
            self.search()

    def search(self):
        self.qemu.clear()
        self.qemu.setPlaceholderText("Searching…")
        self.qemu.setEnabled(False)
        self.problem.hide()
        self.buttons.hide()
        settings = dict(self.library.settings)
        self.task = Task(lambda: find_qemu(settings), self.show_found)

    def show_found(self, found, problem):
        self.task = None
        self.qemu.clear()
        for title, chosen in found or ():
            self.qemu.addItem(title, chosen)
        self.qemu.setEnabled(bool(found))
        self.qemu.setPlaceholderText("Not found")
        self.problem.setText(problem or "Coconut needs its own version of "
                                        "QEMU. Build it, then search again.")
        self.problem.setVisible(not found)
        self.buttons.setVisible(not found)
        if not found:
            return
        current = "windows" if engine.native(self.library.settings) else "wsl"
        wsl = self.library.settings.get("wsl")
        self.qemu.setCurrentIndex(next(
            (i for i, (_, s) in enumerate(found)
             if s.get("engine", current) == current and
             (current == "windows" or not wsl or s.get("wsl") == wsl)), 0))
        self.store()

    def store(self, *_):
        chosen = dict(self.qemu.currentData() or {})
        usual = "windows" if engine.native({}) else "wsl"
        if chosen.get("engine") == usual:
            chosen["engine"] = ""       # A new build is used without asking
        self.library.settings.update(chosen)

    def choose_place(self):
        dialog = EmulatorSettings(self.library.settings, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.library.settings.update(dialog.result_settings())
            self.search()


class DumpsQuestion(Page):
    def __init__(self, dialog):
        super().__init__(
            dialog, "Dumps", "Do you have dumps of your car?",
            "Coconut runs the software of your own car, so it needs a copy "
            "of it.")
        self.guide = Choice("No, show me how to make them",
                            "You need the car and a USB drive.")
        self.ready = Choice("Yes", "Choose them in the next step.")
        self.guide.setChecked(True)
        for choice in (self.guide, self.ready):
            choice.setAutoExclusive(True)
            choice.toggled.connect(lambda _: dialog.refresh())
            self.column.addWidget(choice)
        self.finish()


class StepPage(Page):
    """One step of making dumps, as the model's file describes it"""
    PICTURE = 500                   # units wide, so that no page scrolls

    def __init__(self, dialog, step):
        super().__init__(dialog, step["title"], step["title"],
                         step.get("text", ""))
        if "link" in step:
            link = step["link"]
            button = QPushButton(link["name"])
            button.setEnabled(bool(link.get("url")))
            button.clicked.connect(
                lambda: QDesktopServices.openUrl(QUrl(link["url"])))
            row = QHBoxLayout()
            row.addWidget(button)
            if not link.get("url"):
                row.addWidget(QLabel("Not available yet", objectName="soft"))
            row.addStretch()
            self.column.addLayout(row)
        for entry in step.get("pictures", []):
            path = machines.picture_path(entry.get("file", ""))
            picture = path and Picture(path, "", entry.get("caption", ""),
                                       self.PICTURE)
            if picture and picture.usable:
                self.column.addWidget(picture)
        self.finish()


class Steps(QDialog):
    """Pages with Back and Next. folder is set if the user chose one"""

    def __init__(self, library, parent=None):
        super().__init__(parent)
        self.library, self.folder = library, ""
        self.setWindowTitle("Coconut")
        self.setWindowIcon(style.icon("coconut"))
        self.resize(700, 640)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self.stack = QStackedWidget()
        column.addWidget(self.stack, 1)
        self.foot = QWidget(objectName="foot")
        self.foot.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        row = QHBoxLayout(self.foot)
        row.setContentsMargins(28, 12, 28, 12)
        self.count = QLabel(objectName="soft")
        row.addWidget(self.count, 1)
        self.skip = QPushButton("Skip", autoDefault=False)
        self.skip.clicked.connect(self.reject)
        self.back = QPushButton("Back", autoDefault=False)
        self.back.clicked.connect(lambda: self.go(self.index - 1))
        self.next = QPushButton("Next", objectName="primary", default=True)
        self.next.clicked.connect(self.forward)
        for button in (self.skip, self.back, self.next):
            row.addWidget(button)
        column.addWidget(self.foot)

    @property
    def index(self):
        return self.stack.currentIndex()

    def add_steps(self):
        board = next(iter(self.library.boards.values()), {})
        self.steps = [StepPage(self, step)
                      for step in board.get("guide", {}).get("dump", [])]
        for page in self.steps:
            self.stack.addWidget(page)

    def go(self, index):
        self.stack.setCurrentIndex(index)
        self.next.setFocus()
        self.refresh()
        self.stack.currentWidget().shown()

    def refresh(self):
        page = self.stack.currentWidget()
        self.back.setEnabled(self.index > 0)
        last = self.steps and page is self.steps[-1]
        self.next.setText("Choose the folder…" if last else "Next")
        self.count.setText(
            f"Step {self.steps.index(page) + 1} of {len(self.steps)}"
            if page in self.steps else "")

    def forward(self):
        if self.index < self.stack.count() - 1:
            self.go(self.index + 1)
            return
        folder = QFileDialog.getExistingDirectory(
            self, "Folder with dumps")
        if folder:
            self.folder = folder
            self.accept()


class DumpTutorial(Steps):
    """Only how to dump the car"""

    def __init__(self, library, parent=None):
        super().__init__(library, parent)
        self.setWindowTitle("How to dump your car")
        self.add_steps()
        self.skip.setText("Close")
        self.go(0)


class Welcome(Steps):
    """The first start. Accepted if an IHU is to be added now"""

    def __init__(self, library, change_appearance, parent=None):
        super().__init__(library, parent)
        self.hello = HelloPage(lambda: self.go(1))
        self.settings = SettingsPage(self, change_appearance)
        self.question = DumpsQuestion(self)
        for page in (self.hello, self.settings, self.question):
            self.stack.addWidget(page)
        self.add_steps()
        self.go(0)

    def refresh(self):
        super().refresh()
        page = self.stack.currentWidget()
        self.foot.setVisible(page is not self.hello)
        self.skip.setVisible(page is not self.settings)

    def forward(self):
        if self.stack.currentWidget() is self.question and (
                self.question.ready.isChecked() or not self.steps):
            self.accept()
        else:
            super().forward()
