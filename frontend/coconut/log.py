"""The page with the serial log."""
import re

from PySide6.QtCore import QTimer
from PySide6.QtGui import QColor, QSyntaxHighlighter, QTextCharFormat
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLineEdit,
                               QPlainTextEdit, QToolButton, QVBoxLayout,
                               QWidget)

from . import style
from .session import LOG_LINES

SERIOUS = re.compile(r"exception|abort|assert|unhandled", re.IGNORECASE)


class Highlighter(QSyntaxHighlighter):
    def highlightBlock(self, text):
        if SERIOUS.search(text):
            form = QTextCharFormat()
            form.setForeground(QColor(style.colours()["bad"]))
            self.setFormat(0, len(text), form)


class LogPage(QWidget):
    name, title = "log", "Boot log"

    def __init__(self):
        super().__init__()
        self.session = None
        self.waiting = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 4, 8)
        head = QHBoxLayout()
        self.filter = QLineEdit(placeholderText="Show only lines with…",
                                clearButtonEnabled=True)
        self.filter.setAccessibleName("Log filter")
        head.addWidget(self.filter, 1)
        self.save_button = QToolButton(toolTip="Save the log…")
        self.save_button.setAccessibleName("Save the log")
        self.save_button.clicked.connect(self.save)
        head.addWidget(self.save_button)
        layout.addLayout(head)
        self.view = QPlainTextEdit(readOnly=True, maximumBlockCount=LOG_LINES)
        self.view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.view.setAccessibleName("Boot log")
        self.highlighter = Highlighter(self.view.document())
        layout.addWidget(self.view)
        # Windows CE writes hundreds of lines a second at times
        self.timer = QTimer(self, interval=100, singleShot=True)
        self.timer.timeout.connect(self.flush)
        self.typing = QTimer(self, interval=250, singleShot=True)
        self.typing.timeout.connect(self.rebuild)
        self.filter.textChanged.connect(lambda: self.typing.start())
        self.restyle()

    def restyle(self):
        self.save_button.setIcon(style.icon("save"))
        self.highlighter.rehighlight()

    def show_session(self, session):
        if self.session is session:
            return
        if self.session:
            self.session.logged.disconnect(self.add)
        self.session = session
        if session:
            session.logged.connect(self.add)
        self.rebuild()

    def matching(self, lines):
        wanted = self.filter.text().lower()
        return [li for li in lines if wanted in li.lower()] if wanted \
            else list(lines)

    def rebuild(self):
        self.waiting.clear()
        lines = self.matching(self.session.log) if self.session else []
        self.view.setPlainText("\n".join(lines))
        bar = self.view.verticalScrollBar()
        bar.setValue(bar.maximum())

    def add(self, text):
        self.waiting += self.matching(text.split("\n"))
        if self.waiting and not self.timer.isActive():
            self.timer.start()

    def flush(self):
        # Keeps the position by itself if the user has scrolled up
        if self.waiting:
            self.view.appendPlainText("\n".join(self.waiting))
            self.waiting.clear()

    def save(self):
        if not self.session:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Save the log", f"{self.session.machine.id}.log",
            "Logs (*.log *.txt)")
        if path:
            try:
                with open(path, "w", encoding="utf-8") as f:
                    f.write("\n".join(self.session.log) + "\n")
            except OSError as error:
                self.session.note.emit(f"Not saved: {error.strerror}")
