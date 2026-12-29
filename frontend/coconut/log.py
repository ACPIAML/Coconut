"""The page with the log: the serial port, and what the debugger finds. The
console of the debugger is the same with a line for commands."""
import re

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QSyntaxHighlighter, QTextCharFormat
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLineEdit,
                               QPlainTextEdit, QToolButton, QVBoxLayout,
                               QWidget)

from . import style
from .commands import Commands
from .session import LOG_LINES

SERIOUS = re.compile(r"exception|abort|assert|unhandled", re.IGNORECASE)
OURS = re.compile(r"\[Debugger\]|> |  #\d+ ")
# A line of a backtrace, of code or of memory
PLACE = re.compile(r" {2,}(?:#\d+\s+)?([0-9A-F]{8})\b|([0-9A-F]{8})  ")
KEPT = 200                  # commands


class Highlighter(QSyntaxHighlighter):
    def highlightBlock(self, text):
        colour = "accent" if OURS.match(text) else \
            "bad" if SERIOUS.search(text) else None
        if colour:
            form = QTextCharFormat()
            form.setForeground(QColor(style.colours()[colour]))
            # In a backtrace, only what tells it from the lines around it
            size = text.index("  ", 3) if text.startswith("  #") else \
                len(text)
            self.setFormat(0, size, form)


class CommandLine(QLineEdit):
    """Up and down bring back earlier commands"""
    entered = Signal(str)

    def __init__(self):
        super().__init__()
        self.setPlaceholderText("Debugger command, such as help")
        self.setAccessibleName("Debugger command")
        self.history, self.place = [], 0
        self.returnPressed.connect(self.enter)

    def enter(self):
        text = self.text().strip()
        if text:
            if text not in self.history[-1:]:
                self.history.append(text)
                del self.history[:-KEPT]
        self.place = len(self.history)
        self.clear()
        self.entered.emit(text)

    def keyPressEvent(self, event):
        step = {Qt.Key.Key_Up: -1, Qt.Key.Key_Down: 1}.get(event.key())
        if step is None:
            super().keyPressEvent(event)
            return
        self.place = min(max(self.place + step, 0), len(self.history))
        self.setText((self.history + [""])[self.place])


class LogPage(QWidget):
    name, title = "log", "Log"
    place_chosen = Signal(int, str)     # address and name of a program

    def __init__(self):
        super().__init__()
        self.session = None
        self.waiting = []
        self.at_end = True      # and stays there. Not if the user scrolls up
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
        self.view.setAccessibleName("Log")
        self.view.viewport().installEventFilter(self)
        bar = self.view.verticalScrollBar()
        bar.valueChanged.connect(self.scrolled)
        bar.rangeChanged.connect(self.longer)
        self.highlighter = Highlighter(self.view.document())
        layout.addWidget(self.view, 1)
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

    def eventFilter(self, watched, event):
        """A double click on a line with an address goes there"""
        if event.type() == event.Type.MouseButtonDblClick:
            cursor = self.view.cursorForPosition(event.position().toPoint())
            found = PLACE.match(cursor.block().text())
            if found and self.session:
                context = self.session.debugger.context
                self.place_chosen.emit(
                    int(found[1] or found[2], 16), context.process.name
                    if context and context.process else "")
                return True
        return super().eventFilter(watched, event)

    def showEvent(self, event):
        # Lines that came while it was hidden can have moved it sideways
        super().showEvent(event)
        QTimer.singleShot(0, self, lambda: self.view.horizontalScrollBar()
                          .setValue(0))

    def scrolled(self, value):
        self.at_end = value == self.view.verticalScrollBar().maximum()

    def longer(self):
        """More lines, or less room for them"""
        if self.at_end:
            self.go_to_end()

    def go_to_end(self):
        bar = self.view.verticalScrollBar()
        bar.setValue(bar.maximum())

    def matching(self, lines):
        wanted = self.filter.text().lower()
        return [li for li in lines if wanted in li.lower()] if wanted \
            else list(lines)

    def rebuild(self):
        self.waiting.clear()
        lines = self.matching(self.session.log) if self.session else []
        self.view.setPlainText("\n".join(lines))
        self.go_to_end()

    def add(self, text):
        self.waiting += self.matching(text.split("\n"))
        if self.waiting and not self.timer.isActive():
            self.timer.start()

    def flush(self):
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


class Console(LogPage):
    def __init__(self):
        super().__init__()
        self.commands = {}      # of every session, as each has its own state
        self.layout().setContentsMargins(0, 0, 0, 0)
        # The window has these next to the title
        for widget in (self.filter, self.save_button):
            self.layout().itemAt(0).layout().removeWidget(widget)
        self.filter.setMaximumWidth(280)
        self.line = CommandLine()
        self.line.entered.connect(self.command)
        self.layout().addWidget(self.line)

    def show_session(self, session):
        super().show_session(session)
        self.line.setEnabled(bool(session and session.debugger.board))

    def forget(self, session):
        """Its machine is removed"""
        self.show_session(None)
        self.commands.pop(session, None)

    def command(self, text):
        session = self.session
        if not session:
            return
        if session not in self.commands:
            self.commands[session] = Commands(session.debugger,
                                              self.place_chosen.emit)
        self.commands[session].do(text)
        self.flush()
        self.go_to_end()
