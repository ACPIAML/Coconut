"""Setting up an IHU step by step, for a new one and to change one."""
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
import subprocess
import sys
import threading

from PySide6.QtCore import QProcess, QProcessEnvironment, QRect, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QPainter, QPen
from PySide6.QtWidgets import (QAbstractButton, QButtonGroup, QCheckBox,
                               QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QFrame, QGridLayout, QHBoxLayout,
                               QLabel, QLineEdit, QMessageBox, QProgressBar,
                               QPushButton, QScrollArea, QSpinBox,
                               QStackedWidget, QVBoxLayout, QWidget)

from . import FIRMWARE, ROOT, engine, images, machines, style
from .editor import SlotEditor, safe_identify
from .guide import GuideDialog, Picture, add_pictures, heading, words
from .task import Task

DUMP_GUIDE = ROOT / "docs" / "dump-spec.md"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
GDB_PORT = 1234
OPEN, GOOD, WARN, SKIPPED = "open", "good", "warn", "skipped"


def wsl_command(library, *command):
    """A command where the emulator runs: in WSL on Windows"""
    if sys.platform != "win32":
        return list(command)
    name = library.settings.get("wsl")
    return ["wsl.exe", *(["-d", name] if name else []), "--exec", *command]


class Card(QFrame):
    def __init__(self):
        super().__init__(objectName="card")
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(16, 14, 16, 14)
        self.column.setSpacing(8)
        self.setMaximumWidth(640)


class Page(QScrollArea):
    """One step. status is shown in the list of steps"""
    changed = Signal()

    def __init__(self, wizard, name, title, intro=""):
        super().__init__(widgetResizable=True)
        self.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.wizard, self.name = wizard, name
        content = QWidget(objectName="page")
        self.column = QVBoxLayout(content)
        self.column.setContentsMargins(28, 24, 28, 24)
        self.column.setSpacing(14)
        self.column.addWidget(QLabel(title, objectName="title"))
        if intro:
            self.column.addWidget(words(intro))
        self.setWidget(content)

    def resizeEvent(self, event):
        """Keeps the texts and cards at their greatest width with the margin.
        Qt would find their height for the whole width and cut off lines"""
        left, top, _, bottom = self.column.getContentsMargins()
        space = self.viewport().width() - left - Picture.WIDEST
        self.column.setContentsMargins(left, top, max(left, space), bottom)
        super().resizeEvent(event)

    def status(self):
        return GOOD

    def shown(self):
        """The user has come to this page"""

    def finish(self):
        self.column.addStretch()


class IdentityPage(Page):
    """Name, look and model"""

    def __init__(self, wizard):
        super().__init__(
            wizard, "Name and model", "Name and model",
            "Shown in the list, to tell your IHUs apart.")
        machine = wizard.machine
        card = Card()
        self.edit = QLineEdit(machine.name, maxLength=80)
        self.edit.setClearButtonEnabled(True)
        self.edit.setPlaceholderText("My XC60")
        self.field(card, "Name", self.edit)
        self.name_problem = words("", "warn")
        card.column.addWidget(self.name_problem)
        self.note = QLineEdit(machine.note, maxLength=300)
        self.note.setPlaceholderText(
            "Optional, for example the software version")
        self.field(card, "Note", self.note)
        card.column.addSpacing(4)
        card.column.addWidget(QLabel("Colour", objectName="section"))
        row = QHBoxLayout()
        row.setSpacing(6)
        self.colours = QButtonGroup(self)
        for value, name in machines.COLOURS.items():
            button = Swatch(value, name)
            button.setChecked(value == machine.colour)
            self.colours.addButton(button)
            row.addWidget(button)
        row.addStretch()
        card.column.addLayout(row)
        self.column.addWidget(card)

        self.column.addWidget(heading("Model"))
        self.boards = QButtonGroup(self)
        for board in wizard.library.boards.values():
            screens = ", ".join(f"{s['width']} × {s['height']}"
                                for s in board["screens"])
            button = Choice(board["name"], board["description"] +
                            (f"\nScreen: {screens}" if screens else ""))
            button.setProperty("board", board["id"])
            button.setChecked(board["id"] == wizard.board["id"])
            self.boards.addButton(button)
            self.column.addWidget(button)
        self.boards.buttonClicked.connect(
            lambda b: wizard.change_board(b.property("board")))
        self.edit.textChanged.connect(self.check)
        self.check()
        self.finish()

    @staticmethod
    def field(card, name, widget):
        card.column.addWidget(QLabel(name, objectName="section"))
        card.column.addWidget(widget)
        widget.setAccessibleName(name)

    def check(self, *_):
        name = self.edit.text().strip()
        others = {m.name.casefold() for m in self.wizard.library.machines
                  if m.id != self.wizard.machine.id}
        text = "Give it a name" if not name else \
            "This name is taken" if name.casefold() in others \
            else ""
        self.name_problem.setText(text)
        self.name_problem.setVisible(bool(text))
        self.changed.emit()

    def status(self):
        return GOOD if self.edit.text().strip() else WARN

    def shown(self):
        self.edit.setFocus()
        self.edit.selectAll()

    def store(self, machine):
        machine.name = self.edit.text().strip()
        machine.note = self.note.text().strip()
        machine.colour = self.colours.checkedButton().value


class Swatch(QAbstractButton):
    def __init__(self, value, name):
        super().__init__(checkable=True, toolTip=name)
        self.value = value
        self.setAccessibleName(name)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def sizeHint(self):
        return QSize(32, 32)

    def paintEvent(self, _):
        c = style.colours()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        middle = QRect(7, 7, 18, 18)
        painter.setPen(QPen(QColor(c["soft"]), 1.5) if not self.value
                       else Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self.value) if self.value
                         else Qt.BrushStyle.NoBrush)
        painter.drawEllipse(middle)
        if not self.value:
            painter.drawLine(12, 20, 20, 12)
        if self.isChecked() or self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(
                c["accent" if self.isChecked() else "soft"]), 2))
            painter.drawEllipse(middle.adjusted(-4, -4, 4, 4))


class Choice(QAbstractButton):
    """A large radio button with a description"""

    def __init__(self, title, text):
        super().__init__(checkable=True, text=title)
        self.setAccessibleDescription(text)
        self.setMaximumWidth(640)
        row = QHBoxLayout(self)
        row.setContentsMargins(44, 12, 16, 12)
        column = QVBoxLayout()
        column.setSpacing(2)
        for label in (words(title, "section"), words(text, "soft")):
            label.setAttribute(
                Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            column.addWidget(label)
        row.addLayout(column)

    def sizeHint(self):
        return self.layout().sizeHint()

    def paintEvent(self, _):
        c = style.colours()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        on = self.isChecked()
        painter.setPen(QPen(QColor(
            c["accent" if on or self.hasFocus() else "line"]), 1.5))
        painter.setBrush(QColor(c["panel"]))
        painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 8, 8)
        circle = QRect(16, 14, 16, 16)
        painter.drawEllipse(circle)
        if on:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(c["accent"]))
            painter.drawEllipse(circle.adjusted(4, 4, -4, -4))


class DumpsPage(Page):
    """What dumps are, how to make them, and finding those already there"""

    def __init__(self, wizard):
        guide = wizard.board.get("guide", {})
        super().__init__(wizard, "Your dumps", "Your dumps",
                         guide.get("intro", ""))
        card = Card()
        card.column.addWidget(QLabel("Already have them?",
                                     objectName="section"))
        card.column.addWidget(words(
            "Coconut recognises them by their contents. You can also drop "
            "files or a folder here."))
        row = QHBoxLayout()
        self.find = QPushButton("Search a folder…", objectName="primary")
        self.find.clicked.connect(wizard.choose_folder)
        row.addWidget(self.find)
        row.addStretch()
        card.column.addLayout(row)
        self.results = words("", "soft")
        self.results.hide()
        card.column.addWidget(self.results)
        self.column.addWidget(card)

        self.column.addWidget(heading("What this model needs"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(2, 1)
        for i, slot in enumerate(wizard.board["storage"]):
            size = f", {images.size_text(slot['size'])}" \
                if slot.get("size") else ""
            grid.addWidget(words(slot["name"] + size, "section"), i, 0,
                           Qt.AlignmentFlag.AlignTop)
            grid.addWidget(QLabel(
                "Required" if slot.get("required") else "Optional",
                objectName="soft"), i, 1, Qt.AlignmentFlag.AlignTop)
            grid.addWidget(words(slot.get("missing", "")), i, 2)
        self.column.addLayout(grid)
        self.guide = guide
        if guide.get("get"):
            button = QPushButton("How to make dumps…")
            button.clicked.connect(self.explain)
            self.column.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
        add_pictures(self.column, guide.get("pictures", [])[:1])
        self.column.addWidget(words(
            "Dumps contain personal data and copyrighted software. Do not "
            "share them.", "soft"))
        self.finish()

    def explain(self):
        dialog = GuideDialog("How to make dumps", self.guide, self)
        if DUMP_GUIDE.is_file():
            button = QPushButton("Open the dumping guide")
            button.setToolTip(str(DUMP_GUIDE))
            button.clicked.connect(self.open_guide)
            dialog.buttons.addButton(
                button, QDialogButtonBox.ButtonRole.ActionRole)
        dialog.exec()

    @staticmethod
    def open_guide():
        # Windows may have no program for .md files
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(DUMP_GUIDE))):
            QDesktopServices.openUrl(QUrl.fromLocalFile(
                str(DUMP_GUIDE.parent)))

    def searching(self, folder):
        self.find.setEnabled(False)
        self.results.setText(f"Searching {folder}…")
        self.results.show()

    def show_found(self, folder, found, problem):
        self.find.setEnabled(True)
        lines = []
        for slot in self.wizard.board["storage"]:
            files = found.get(slot["kind"], [])
            if files:
                lines.append(f"✓  {slot['name']}: " + ", ".join(
                    Path(p).name for p, _ in files))
        parts = found.get("partition", [])
        if parts:
            lines.append("✓  Single partitions: " + ", ".join(
                Path(p).name for p, _ in parts))
        self.results.setText(
            problem or (f"Found in {folder}:\n" + "\n".join(lines) if lines
                        else f"No dumps found in {folder}"))
        self.results.show()

    def status(self):
        return GOOD if any(s.file.path()
                           for s in self.wizard.slots.values()) else OPEN


class SlotPage(Page):
    """One chip or disk: its file, and how to get it"""

    def __init__(self, wizard, slot, saved):
        guide = slot.get("guide", {})
        super().__init__(wizard, slot["name"], slot["name"],
                         guide.get("intro", ""))
        self.slot = slot
        card = Card()
        card.column.addWidget(QLabel(
            "Your dump" if slot.get("required") else "Your dump (optional)",
            objectName="section"))
        self.editor = SlotEditor(slot, saved)
        self.editor.changed.connect(self.changed)
        card.column.addWidget(self.editor)
        if slot.get("builder") == "hdd-folders":
            self.builder = DiskBuilder(wizard)
            self.builder.built.connect(self.editor.file.choose)
            card.column.addWidget(self.builder)
        self.column.addWidget(card)
        if guide.get("get") or guide.get("checks"):
            button = QPushButton("How to get it…")
            button.clicked.connect(lambda: GuideDialog(
                f"How to get it: {slot['name']}", guide, self).exec())
            self.column.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
        add_pictures(self.column, guide.get("pictures", [])[:1])
        self.finish()

    def status(self):
        if self.editor.file.path():
            return WARN if self.editor.warning else GOOD
        return WARN if self.slot.get("required") else SKIPPED


class BlankDiskDialog(QDialog):
    """Explains a blank hard disk before one is made"""

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Create a blank hard disk")
        self.setFixedWidth(500)
        column = QVBoxLayout(self)
        column.setContentsMargins(24, 20, 24, 18)
        column.setSpacing(8)
        column.addWidget(words(
            "Nine empty partitions, for an IHU without a copy of its hard "
            "disk. The IHU adds the folders and databases it needs."))
        for title, lines in (
                ("Works", ("Home screen", "Radio")),
                ("Does not work", ("Navigation",
                                   "Voice recognition", "Owner's manual")),
                ("Not known", ("Apps that need files from the disk, such as "
                               "the browser",))):
            column.addWidget(heading(title))
            for line in lines:
                column.addWidget(QLabel(f"•  {line}"))
        column.addSpacing(6)
        column.addWidget(words("You can switch to a real copy later.", "soft"))
        column.addSpacing(8)
        buttons = QDialogButtonBox()
        self.create = QPushButton("Choose where to save…",
                                  objectName="primary")
        buttons.addButton(self.create, QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton(QPushButton("Cancel"),
                          QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        column.addWidget(buttons)


class DiskBuilder(QWidget):
    """Runs tools/make_hdd.py"""
    built = Signal(str)

    def __init__(self, wizard):
        super().__init__()
        self.wizard = wizard
        self.process = None
        self.output = self.messages = ""
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.button = QPushButton("Make a disk from folders…")
        self.button.setToolTip("Choose the folder that contains HDD1, HDD2 "
                               "and so on")
        self.button.clicked.connect(self.choose)
        row.addWidget(self.button)
        self.empty_button = QPushButton("Create a blank hard disk…")
        self.empty_button.clicked.connect(self.choose_empty)
        row.addWidget(self.empty_button)
        self.progress = QProgressBar(maximum=0, textVisible=False,
                                     visible=False)
        self.progress.setMaximumWidth(140)
        row.addWidget(self.progress)
        row.addStretch()
        column.addLayout(row)
        self.text = words("")
        self.text.hide()
        column.addWidget(self.text)

    @property
    def busy(self):
        return self.process is not None

    def say(self, text, name="soft"):
        self.text.setText(text)
        self.text.setObjectName(name)
        self.text.style().polish(self.text)
        self.text.setVisible(bool(text))

    def choose(self):
        source = QFileDialog.getExistingDirectory(
            self, "Folder that contains HDD1, HDD2 and so on", str(FIRMWARE))
        if not source:
            return
        folders = machines.disk_folders(source)
        if not folders:
            self.say("No folders named HDD1, HDD2 and so on in "
                     f"{source}", "warn")
            return
        output = self.ask_output("HDD")
        if output:
            self.build(source, output, folders)

    def choose_empty(self):
        if BlankDiskDialog(self).exec() != QDialog.DialogCode.Accepted:
            return
        output = self.ask_output("HDD blank")
        if output:
            self.build(None, output)

    def ask_output(self, name):
        target, n = FIRMWARE / f"{name}.qcow2", 2
        while target.exists():
            target, n = FIRMWARE / f"{name} {n}.qcow2", n + 1
        return QFileDialog.getSaveFileName(
            self, "Save the disk image as", str(target),
            "Disk images (*.qcow2)")[0]

    def build(self, source, output, folders=()):
        """Without a source, the disk is empty"""
        self.output, self.messages = str(Path(output)), ""
        # wslpath takes forward slashes, which nothing on the way changes
        paths = [Path(p).as_posix()
                 for p in (ROOT / "tools/make_hdd.py", source or ROOT, output)]
        what = '"$2"' if source else "--empty"
        script = f'exec python3 -u "$1" {what} "$3"'
        if sys.platform == "win32":
            what = what.replace("$2", "$b")
            script = ('a=$(wslpath -u "$1") && b=$(wslpath -u "$2") && '
                      'c=$(wslpath -u "$(dirname "$3")")/$(basename "$3") && '
                      f'exec python3 -u "$a" {what} "$c"')
        command = wsl_command(self.wizard.library, "sh", "-c", script, "sh",
                              *paths)
        self.process = QProcess(self)
        if engine.native(self.wizard.library.settings):
            command = [*engine.helper("make-hdd", ROOT / "tools/make_hdd.py"),
                       str(source) if source else "--empty", self.output]
            environment = QProcessEnvironment()
            for name, value in engine.environment().items():
                environment.insert(name, value)
            self.process.setProcessEnvironment(environment)
        self.process.setProcessChannelMode(
            QProcess.ProcessChannelMode.MergedChannels)
        self.process.finished.connect(self.finished)
        self.process.errorOccurred.connect(self.failed)
        self.button.setEnabled(False)
        self.empty_button.setEnabled(False)
        self.progress.show()
        self.say(f"Making the disk from {', '.join(folders)}…" if source
                 else "Making a blank disk…")
        self.process.start(command[0], command[1:])

    def failed(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.finished(1)

    def finished(self, code, *_):
        if not self.process:
            return
        text = bytes(self.process.readAll()).replace(b"\0", b"").decode(
            "utf-8", "replace").strip()
        self.process.deleteLater()
        self.process = None
        self.button.setEnabled(True)
        self.empty_button.setEnabled(True)
        self.progress.hide()
        if code or not Path(self.output).is_file():
            self.say("Could not make the disk. " + (
                text or "The program for it did not start.")[-800:], "warn")
            return
        self.say("")                    # The page shows the new file
        self.built.emit(self.output)

    def stop(self):
        if self.process:
            process, self.process = self.process, None
            process.kill()
            process.waitForFinished(2000)


class OptionsPage(Page):
    """How it is emulated"""

    def __init__(self, wizard, options):
        super().__init__(
            wizard, "Options", "Options",
            "You can change these later while the IHU is off.")
        machine, board = wizard.machine, wizard.board
        self.options = {}
        self.group("Storage")
        self.read_only = QCheckBox("On", checked=machine.read_only)
        self.row("Read-only disks", "Everything the IHU saves is lost when "
                                    "you switch it off.", self.read_only)
        self.full_start = QCheckBox("On", checked=machine.full_start)
        self.row("Full start", "Starts Windows without the IHU's own startup "
                               "snapshot. Needed for a modified system.",
                 self.full_start)
        self.group("Picture and sound")
        self.graphics = self.combo(machines.GRAPHICS, machine.graphics)
        self.row("Graphics", "Try software if the picture is wrong or black.",
                 self.graphics)
        self.sound = QCheckBox("On", checked=machine.sound)
        self.row("Sound", "", self.sound)
        if board["options"]:
            self.group("Hardware")
            for option in board["options"]:
                choice = self.combo(
                    [(e["id"], e["name"]) for e in option["choices"]],
                    options.get(option["id"], option.get("default")))
                self.row(option["name"], option.get("description", ""),
                         choice)
                self.options[option["id"]] = choice
        self.group("Debugging")
        self.agent = QCheckBox("On", checked=machine.agent)
        if board.get("agent"):
            self.row("Helper in Windows CE", "Copies files to the IHU and "
                                             "starts programs in it. Runs "
                                             "in memory only.",
                     self.agent)
        self.hardware_log = QCheckBox("On", checked=machine.hardware_log)
        self.row("Hardware log", "Records access to hardware that is not "
                                 "emulated. The file can grow large.",
                 self.hardware_log)
        self.gdb = QCheckBox("On", checked=machine.debug_port > 0)
        self.row("GDB server", "Lets GDB, Ghidra or IDA on this PC debug the "
                               "IHU.", self.gdb)
        self.port = QSpinBox(minimum=1024, maximum=65535,
                             value=machine.debug_port or GDB_PORT)
        self.row("GDB port", "Connect the debugger to this port of "
                             "localhost.", self.port)
        self.wait = QCheckBox("On", checked=machine.debug_wait)
        self.row("Wait at power-on", "Lets you connect the debugger before "
                                     "the first instruction.", self.wait)
        self.gdb.toggled.connect(self.check)
        self.arguments = QLineEdit(machine.arguments)
        self.arguments.setPlaceholderText("None")
        self.arguments.textChanged.connect(self.check)
        self.row("QEMU arguments", "Added to the end of the command line.",
                 self.arguments)
        self.problem = words("", "warn")
        self.column.addWidget(self.problem)
        self.check()
        self.finish()

    def group(self, name):
        self.column.addWidget(heading(name))
        card = Card()
        card.column.setSpacing(14)
        self.rows = card.column
        self.column.addWidget(card)

    def row(self, name, text, widget):
        row = QHBoxLayout()
        row.setSpacing(20)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        texts.addWidget(words(name, "section"))
        if text:
            texts.addWidget(words(text, "soft"))
        row.addLayout(texts, 1)
        widget.setFixedWidth(190)
        row.addWidget(widget, 0, Qt.AlignmentFlag.AlignTop)
        self.rows.addLayout(row)
        widget.setAccessibleName(name)
        widget.setAccessibleDescription(text)

    def combo(self, entries, value):
        box = QComboBox()
        for name, text in entries:
            box.addItem(text, name)
        box.setCurrentIndex(max(0, box.findData(value)))
        box.wheelEvent = lambda event: event.ignore()
        return box

    def check(self, *_):
        self.port.setEnabled(self.gdb.isChecked())
        self.wait.setEnabled(self.gdb.isChecked())
        problem = ""
        try:
            machines.split_arguments(self.arguments.text())
        except machines.SetupError as error:
            problem = str(error)
        self.problem.setText(problem)
        self.problem.setVisible(bool(problem))
        self.changed.emit()

    def status(self):
        return WARN if self.problem.text() else GOOD

    def chosen(self):
        return {i: c.currentData() for i, c in self.options.items()}

    def store(self, machine):
        machine.options = self.chosen()
        machine.graphics = self.graphics.currentData()
        machine.sound = self.sound.isChecked()
        machine.agent = self.agent.isChecked()
        machine.read_only = self.read_only.isChecked()
        machine.full_start = self.full_start.isChecked()
        machine.hardware_log = self.hardware_log.isChecked()
        machine.debug_port = self.port.value() if self.gdb.isChecked() else 0
        machine.debug_wait = self.wait.isChecked()
        machine.arguments = self.arguments.text().strip()


class ReviewPage(Page):
    """Checks everything together, as a start would"""
    SYMBOLS = {GOOD: "✓", WARN: "!", SKIPPED: "–", OPEN: "…"}

    def __init__(self, wizard):
        super().__init__(
            wizard, "Check", "Check")
        self.card = Card()
        self.column.addWidget(self.card)
        self.lines = None
        self.start_now = QCheckBox(f"Start it after “{wizard.done_text}”")
        self.start_now.setVisible(wizard.new)
        self.column.addWidget(self.start_now)
        self.run_number = 0
        self.checked = {}
        self.finish()

    def status(self):
        return OPEN if not self.checked else \
            WARN if WARN in self.checked.values() else GOOD

    def shown(self):
        if self.lines:
            self.lines.deleteLater()
        self.lines = QWidget()
        self.grid = QGridLayout(self.lines)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(12)
        self.grid.setVerticalSpacing(10)
        self.grid.setColumnStretch(2, 1)
        self.card.column.addWidget(self.lines)
        self.checked, self.labels = {}, {}
        for i, page in enumerate(self.wizard.pages[:-1]):
            if isinstance(page, DumpsPage):
                continue
            text = {GOOD: "Ready", SKIPPED: "None. " + getattr(
                page, "slot", {}).get("missing", "")}.get(
                    page.status(), "Needs a correction")
            if isinstance(page, SlotPage) and page.editor.file.path():
                text = Path(page.editor.file.path()).name + (
                    f": {page.editor.detail.text()}" if page.editor.warning
                    else "")
            elif isinstance(page, SlotPage) and page.status() == WARN:
                text = "Choose a file"
            elif isinstance(page, IdentityPage) and page.status() == GOOD:
                text = (f"{page.edit.text().strip()}, "
                        f"{self.wizard.board['name']}")
            self.line(str(i), page.name, page.status(), text)
        self.line("dumps", "Dumps together", OPEN, "Checking…")
        self.line("emulator", "Emulator", OPEN, "Checking…")
        self.run_number += 1
        number, library = self.run_number, self.wizard.library
        machine = self.wizard.result_machine()
        self.wizard.background(
            lambda: (number, "dumps", self.try_dumps(library, machine)),
            self.show_result)
        self.wizard.background(
            lambda: (number, "emulator", self.try_emulator(library)),
            self.show_result)

    def line(self, key, name, status, text):
        row = self.grid.rowCount()
        symbol = QLabel()
        self.grid.addWidget(symbol, row, 0, Qt.AlignmentFlag.AlignTop)
        self.grid.addWidget(QLabel(name, objectName="section"), row, 1,
                            Qt.AlignmentFlag.AlignTop)
        label = words("")
        self.grid.addWidget(label, row, 2)
        self.labels[key] = symbol, label
        self.set_line(key, status, text)

    def set_line(self, key, status, text):
        symbol, label = self.labels[key]
        self.checked[key] = status
        symbol.setText(self.SYMBOLS[status])
        symbol.setObjectName({GOOD: "good", WARN: "warn"}.get(status, "soft"))
        symbol.style().polish(symbol)
        label.setText(text)

    @staticmethod
    def try_dumps(library, machine):
        machine.id = f"check-{threading.get_ident()}"
        try:
            machines.prepare(library, machine)
            return GOOD, "They match"
        except machines.SetupError as error:
            return WARN, str(error)
        finally:
            library.cache(machine).unlink(missing_ok=True)

    @staticmethod
    def try_emulator(library):
        test = ("import os,sys;sys.exit(3*(not os.access(os.path.expanduser("
                "sys.argv[1])+'/qemu-system-arm',os.X_OK)))")
        build = engine.build_folder(library.settings)
        if engine.native(library.settings):
            if Path(build, "qemu-system-arm.exe").is_file():
                return GOOD, "Installed"
            return WARN, f"QEMU is missing in {build}"
        try:
            done = subprocess.run(
                wsl_command(library, "python3", "-c", test, build),
                capture_output=True, timeout=60, creationflags=NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired):
            return WARN, ("WSL is needed but does not answer. Install it "
                          "with “wsl --install”")
        if done.returncode == 3:
            return WARN, ("Not built yet: run scripts/build.sh in WSL "
                          f"(missing in {build})")
        if done.returncode:
            output = (done.stdout + done.stderr).replace(b"\0", b"")
            return WARN, "WSL failed: " + \
                output.decode("utf-8", "replace").strip()[-400:]
        return GOOD, "Installed"

    def show_result(self, result, problem):
        if result:
            number, key, (status, text) = result
            if number != self.run_number:
                return
            self.set_line(key, status, text)
        else:
            for key in ("dumps", "emulator"):
                if self.checked.get(key) == OPEN:
                    self.set_line(key, WARN, problem)
                    break
        self.changed.emit()


class StepButton(QAbstractButton):
    """An entry in the list of steps, with its number or state"""

    def __init__(self, number, page):
        super().__init__(checkable=True, text=page.name)
        self.number, self.page = number, page
        self.visited = False
        self.setFixedHeight(40)

    def sizeHint(self):
        return QSize(180, 40)

    def paintEvent(self, _):
        c = style.colours()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = self.rect().adjusted(8, 2, -8, -2)
        if self.isChecked() or self.underMouse() and self.isEnabled():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(
                c["chosen" if self.isChecked() else "hover"]))
            painter.drawRoundedRect(area, 6, 6)
        if self.hasFocus():
            painter.setPen(QColor(c["accent"]))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(area, 6, 6)
        status = self.page.status() if self.visited else OPEN
        circle = QRect(area.left() + 10, area.center().y() - 10, 22, 22)
        colour = {GOOD: "good", WARN: "warn"}.get(status, "soft")
        painter.setPen(QPen(QColor(c[colour]), 1.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(circle)
        font = QFont(self.font())
        font.setPointSizeF(font.pointSizeF() - 1)
        painter.setFont(font)
        painter.drawText(circle, Qt.AlignmentFlag.AlignCenter,
                         {GOOD: "✓", WARN: "!", SKIPPED: "–"}.get(
                             status, str(self.number)))
        font = QFont(self.font())
        if self.isChecked():
            font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(c["text" if self.isEnabled() else "soft"]))
        painter.drawText(area.adjusted(42, 0, -4, 0),
                         Qt.AlignmentFlag.AlignVCenter, self.text())


class IhuWizard(QDialog):
    """Changes machine only when it is accepted"""

    def __init__(self, library, machine, parent=None, new=False):
        super().__init__(parent)
        self.library, self.machine, self.new = library, machine, new
        self.board = library.boards.get(machine.board) or \
            next(iter(library.boards.values()))
        self.done_text = "Add" if new else "Save"
        self.start_now = False
        self.found, self.tasks, self.pages, self.steps = {}, set(), [], []
        self.slots = {}
        self.closed = False
        self.setAcceptDrops(True)
        self.setWindowTitle("Add an IHU" if new else f"{machine.name}: setup")
        self.setMinimumSize(760, 520)
        self.resize(940, 740)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        side = QWidget(objectName="side")
        side.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        side.setFixedWidth(210)
        self.rail = QVBoxLayout(side)
        self.rail.setContentsMargins(0, 20, 0, 16)
        self.rail.setSpacing(2)
        outer.addWidget(side)
        main = QVBoxLayout()
        main.setSpacing(0)
        self.stack = QStackedWidget()
        main.addWidget(self.stack, 1)
        foot = QWidget(objectName="foot")
        foot.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        row = QHBoxLayout(foot)
        row.setContentsMargins(28, 12, 28, 12)
        self.hint = words("", "soft")
        row.addWidget(self.hint, 1)
        self.cancel = QPushButton("Cancel", autoDefault=False)
        self.cancel.clicked.connect(self.reject)
        self.back = QPushButton("Back", autoDefault=False)
        self.back.clicked.connect(lambda: self.go(self.index - 1))
        self.next = QPushButton("Next")
        self.next.clicked.connect(lambda: self.go(self.index + 1))
        self.save = QPushButton(self.done_text)
        self.save.clicked.connect(self.accept)
        for button in (self.cancel, self.back, self.next, self.save):
            row.addWidget(button)
        main.addWidget(foot)
        outer.addLayout(main, 1)

        self.build_pages(machine.storage, machine.options)
        self.go(0)
        self.original = asdict(self.result_machine())
        if new and FIRMWARE.is_dir():
            self.find(FIRMWARE)

    # Pages

    def build_pages(self, storage, options):
        while self.rail.count():
            item = self.rail.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for page in self.pages:
            self.stack.removeWidget(page)
            page.deleteLater()
        slots = [SlotPage(self, slot, storage.get(slot["id"], {}))
                 for slot in self.board["storage"]]
        self.slots = {p.slot["id"]: p.editor for p in slots}
        self.identity = IdentityPage(self)
        self.dumps = DumpsPage(self)
        self.options = OptionsPage(self, options)
        self.review = ReviewPage(self)
        self.pages = [self.identity, self.dumps, *slots, self.options,
                      self.review]
        self.steps = []
        group = QButtonGroup(self)
        for i, page in enumerate(self.pages):
            self.stack.addWidget(page)
            button = StepButton(i + 1, page)
            button.clicked.connect(lambda _=False, n=i: self.go(n))
            group.addButton(button)
            self.rail.addWidget(button)
            self.steps.append(button)
            button.visited = not self.new and page is not self.review
            page.changed.connect(self.refresh)
        self.rail.addStretch()
        self.offer(self.found)

    def change_board(self, name):
        """Similar units share most of the setup: keep what fits"""
        if name == self.board["id"]:
            return
        current = self.result_machine()
        self.board = self.library.boards[name]
        current.board = name
        self.machine, original = current, self.machine
        self.build_pages(current.storage, current.options)
        self.machine = original
        self.go(0)

    @property
    def index(self):
        return self.stack.currentIndex()

    def go(self, index):
        self.stack.setCurrentIndex(index)
        self.steps[index].setChecked(True)
        for button in self.steps[:index + 1]:
            button.visited = True
        self.refresh()
        (self.next if self.next.isVisibleTo(self) else self.save).setFocus()
        self.pages[index].shown()

    def refresh(self):
        if not self.steps or self.index < 0:
            return
        last = self.index == len(self.pages) - 1
        self.back.setEnabled(self.index > 0)
        self.next.setVisible(not last)
        # For a new one the steps lead to it, an old one can be saved anywhere
        self.save.setVisible(last or not self.new)
        main = self.save if last else self.next
        for button in (self.next, self.save):
            name = "primary" if button is main else ""
            if button.objectName() != name:
                button.setObjectName(name)
                button.style().polish(button)
            button.setDefault(button is main)
        named = self.identity.status() == GOOD
        usable = named and self.options.status() == GOOD
        self.save.setEnabled(usable)
        page = self.pages[self.index]
        self.next.setEnabled(named or page is not self.identity)
        self.next.setText("Skip" if isinstance(page, SlotPage) and
                          not page.editor.file.path() else "Next")
        missing = [s.slot["name"] for s in self.slots.values()
                   if s.slot.get("required") and not s.file.path()]
        hint = ""
        if last and not usable:
            hint = "Some steps marked with ! need a correction"
        elif last and missing:
            hint = (f"It cannot start without the {' and '.join(missing)}. "
                    "You can add that later")
        self.hint.setText(hint)
        self.review.start_now.setEnabled(not missing)
        for button in self.steps:
            button.update()

    # Dumps

    def background(self, work, receiver):
        def forget(*_):
            self.tasks.discard(task)
        task = Task(work, receiver)
        self.tasks.add(task)
        task.done.connect(forget, Qt.ConnectionType.QueuedConnection)

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(
            self, "Folder with dumps",
            str(FIRMWARE if FIRMWARE.is_dir() else Path.home()))
        if folder:
            self.find(folder)

    def find(self, folder):
        board = self.board
        self.dumps.searching(folder)
        self.background(
            lambda: (folder, machines.find_dumps(board, folder)),
            self.show_found)

    def show_found(self, result, problem):
        if self.closed:
            return
        folder, found = result or ("", {})
        untouched = asdict(self.result_machine()) == self.original
        for kind, entries in found.items():
            known = self.found.setdefault(kind, [])
            known += [e for e in entries if e not in known]
        self.offer(found)
        self.dumps.show_found(folder, found, problem)
        if untouched:           # What Coconut fills in is no change to lose
            self.original = asdict(self.result_machine())
        self.refresh()

    def offer(self, found):
        for editor in self.slots.values():
            editor.offer(found, choose=self.new)

    def dragEnterEvent(self, event):
        if any(u.isLocalFile() for u in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        event.acceptProposedAction()
        for url in event.mimeData().urls():
            if url.isLocalFile():
                self.take(Path(url.toLocalFile()))

    def take(self, path):
        """Use a file or folder that was dropped on the window"""
        if path.is_dir():
            self.go(self.pages.index(self.dumps))
            self.find(str(path))
            return
        info, problem = safe_identify(str(path))
        for page in self.pages:
            if isinstance(page, SlotPage) and \
                    machines.slot_accepts(page.slot, info):
                page.editor.file.choose(str(path))
                self.go(self.pages.index(page))
                return
        self.hint.setText(f"{path.name}: " + (
            problem or "not used by this model on its own. For single "
                       "partitions, see “Replace partitions”" if info else
            problem or "not recognised as a dump"))

    # The end

    def result_machine(self):
        machine = deepcopy(self.machine)
        machine.board = self.board["id"]
        machine.storage = {i: r for i, s in self.slots.items()
                           if (r := s.result())}
        self.identity.store(machine)
        self.options.store(machine)
        return machine

    @property
    def builders(self):
        return self.findChildren(DiskBuilder)

    def leave(self):
        """Return whether work in progress may be ended"""
        if not any(b.busy for b in self.builders):
            return True
        answer = QMessageBox.question(
            self, "Coconut", "Stop making the disk image?")
        return answer == QMessageBox.StandardButton.Yes

    def accept(self):
        if not self.save.isEnabled() or not self.leave():
            return
        for name, value in vars(self.result_machine()).items():
            setattr(self.machine, name, value)
        self.start_now = self.new and self.review.start_now.isChecked() and \
            self.review.start_now.isEnabled()
        self.end()
        super().accept()

    def reject(self):
        if not self.leave():
            return
        if asdict(self.result_machine()) != self.original:
            answer = QMessageBox.question(
                self, "Coconut", "Discard your changes?")
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.end()
        super().reject()

    def end(self):
        self.closed = True
        for builder in self.builders:
            builder.stop()
