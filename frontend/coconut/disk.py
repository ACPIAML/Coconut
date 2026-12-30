"""Making a hard disk: from copied folders, or a blank one in its own window."""
from pathlib import Path
import sys

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, Qt, Signal
from PySide6.QtWidgets import (QDialog, QFileDialog, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QLineEdit, QProgressBar,
                               QPushButton, QVBoxLayout, QWidget)

from . import FIRMWARE, ROOT, engine, style
from .guide import heading, words

SCRIPT = ROOT / "tools/make_hdd.py"


def new_name(name):
    """A file that does not exist yet"""
    target, n = FIRMWARE / f"{name}.qcow2", 2
    while target.exists():
        target, n = FIRMWARE / f"{name} {n}.qcow2", n + 1
    return target


class DiskMaker(QObject):
    """Runs tools/make_hdd.py"""
    done = Signal(str)          # The file
    failed = Signal(str)        # Why

    def __init__(self, library, parent=None):
        super().__init__(parent)
        self.library = library
        self.process = None
        self.output = ""

    @property
    def busy(self):
        return self.process is not None

    def start(self, source, output):
        """Without a source, the disk only has a map without roads"""
        self.output = str(Path(output))
        self.process = QProcess(self)
        if engine.native(self.library.settings):
            command = [*engine.helper("make-hdd", SCRIPT),
                       *([str(source)] if source else ["--empty", "--map"]),
                       self.output]
            environment = QProcessEnvironment()
            for name, value in engine.environment().items():
                environment.insert(name, value)
            self.process.setProcessEnvironment(environment)
        else:
            command = self.wsl_command(source, output)
        self.process.setProcessChannelMode(
            QProcess.ProcessChannelMode.MergedChannels)
        self.process.finished.connect(self.finished)
        self.process.errorOccurred.connect(self.not_started)
        self.process.start(command[0], command[1:])

    def wsl_command(self, source, output):
        # wslpath takes forward slashes, which nothing on the way changes
        paths = [Path(p).as_posix() for p in (SCRIPT, source or ROOT, output)]
        what = '"$2"' if source else "--empty --map"
        script = f'exec python3 -u "$1" {what} "$3"'
        if sys.platform == "win32":
            what = what.replace("$2", "$b")
            script = ('a=$(wslpath -u "$1") && b=$(wslpath -u "$2") && '
                      'c=$(wslpath -u "$(dirname "$3")")/$(basename "$3") && '
                      f'exec python3 -u "$a" {what} "$c"')
        return engine.wsl_command(self.library.settings, "sh", "-c", script,
                                  "sh", *paths)

    def not_started(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.finished(1)

    def finished(self, code, *_):
        if not self.process:
            return
        text = bytes(self.process.readAll()).replace(b"\0", b"").decode(
            "utf-8", "replace").strip()
        self.process.deleteLater()
        self.process = None
        if code or not Path(self.output).is_file():
            self.failed.emit("Could not make the disk. " + (
                text or "The program for it did not start.")[-800:])
        else:
            self.done.emit(self.output)

    def stop(self):
        if self.process:
            process, self.process = self.process, None
            process.kill()
            process.waitForFinished(2000)
            try:
                Path(self.output + ".tmp").unlink(missing_ok=True)
            except OSError:
                pass            # Still in use for a moment


class BlankDiskWindow(QDialog):
    """Shows what a blank hard disk has and what it lacks, and makes one"""

    def __init__(self, library, contents, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Blank hard disk")
        self.setMinimumWidth(640)
        self.maker = DiskMaker(library, self)
        self.maker.done.connect(self.accept)
        self.maker.failed.connect(self.show_problem)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        column = QVBoxLayout()
        column.setContentsMargins(28, 24, 28, 24)
        column.setSpacing(14)
        column.addWidget(QLabel("Blank hard disk", objectName="title"))
        column.addWidget(words("For an IHU without a copy of its hard disk. "
                               "You can switch to a real copy later.", "soft"))
        column.addWidget(self.abilities(contents))
        column.addWidget(heading("Save as"))
        row = QHBoxLayout()
        self.path = QLineEdit(str(new_name("HDD blank")))
        self.path.setAccessibleName("Save as")
        self.path.textChanged.connect(self.check)
        row.addWidget(self.path, 1)
        self.browse = QPushButton("Browse…", autoDefault=False)
        self.browse.clicked.connect(self.choose)
        row.addWidget(self.browse)
        column.addLayout(row)
        self.problem = words("", "warn")
        self.problem.hide()
        column.addWidget(self.problem)
        column.addStretch()
        outer.addLayout(column, 1)

        foot = QWidget(objectName="foot")
        foot.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        row = QHBoxLayout(foot)
        row.setContentsMargins(28, 12, 28, 12)
        self.progress = QProgressBar(maximum=0, textVisible=False,
                                     visible=False)
        self.progress.setMaximumWidth(160)
        row.addWidget(self.progress)
        row.addStretch()
        cancel = QPushButton("Cancel", autoDefault=False)
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        self.create = QPushButton("Create", objectName="primary", default=True)
        self.create.clicked.connect(self.make)
        row.addWidget(self.create)
        outer.addWidget(foot)
        self.create.setFocus()

    @staticmethod
    def abilities(contents):
        card = QFrame(objectName="card")
        grid = QGridLayout(card)
        grid.setContentsMargins(16, 14, 16, 14)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        for i, (name, title, icon, colour) in enumerate((
                ("works", "Works", "check", "good"),
                ("missing", "Does not work", "close", "warn"),
                ("untested", "Not tested", "unknown", "soft"))):
            grid.addWidget(QLabel(title, objectName="section"), 0, i * 2, 1, 2)
            for line, text in enumerate(contents[name], 1):
                mark = QLabel()
                mark.setPixmap(style.icon(icon, colour).pixmap(14, 14))
                grid.addWidget(mark, line, i * 2)
                grid.addWidget(QLabel(text), line, i * 2 + 1)
            grid.setColumnStretch(i * 2 + 1, 1)
        return card

    def choose(self):
        # A file that exists is refused below, so there is nothing to confirm
        path = QFileDialog.getSaveFileName(
            self, "Save the disk image as", self.path.text(),
            "Disk images (*.qcow2)",
            options=QFileDialog.Option.DontConfirmOverwrite)[0]
        if path:
            self.path.setText(str(Path(path)))

    def check(self):
        """Never replaces a file: it could be a dump"""
        text = self.path.text().strip()
        path = Path(text)
        problem = ""
        if text and path.exists():
            problem = "This file already exists. Choose another name."
        elif text and not (path.is_absolute() and path.parent.is_dir()):
            problem = "This folder does not exist."
        self.show_problem(problem)
        self.create.setEnabled(bool(text) and not problem)
        return self.create.isEnabled()

    def show_problem(self, text):
        self.set_busy(False)
        self.problem.setText(text)
        self.problem.setVisible(bool(text))

    def set_busy(self, busy):
        self.progress.setVisible(busy)
        for widget in (self.path, self.browse, self.create):
            widget.setEnabled(not busy)

    def make(self):
        if self.check():
            self.set_busy(True)
            self.maker.start(None, self.path.text().strip())

    def done(self, result):
        """However it is closed"""
        self.maker.stop()
        super().done(result)
