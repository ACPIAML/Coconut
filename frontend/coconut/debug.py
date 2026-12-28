"""The page for the maker's debug board: its parts, and the debugger that
Windows CE only offers when the board is connected."""
from collections import deque
import re

from PySide6.QtCore import QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QCheckBox, QGridLayout, QHBoxLayout, QLabel,
                               QLineEdit, QMessageBox, QPlainTextEdit,
                               QPushButton, QStackedWidget, QVBoxLayout, QWidget)

from . import style
from .session import OFF, PAUSED, RUNNING, STARTING

PROMPT = ":DBG:"
HELP = """A development board that cars do not have. With it, a debugger opens \
when a program crashes. The IHU then stands still until you restart it.

DM 40B02000 shows memory at a physical address.
LS lists the log files."""
OTHERS = re.compile(r"PID:[0-9A-F]{8} TID:(?!.*(JIT|<E>))", re.IGNORECASE)
ENTERED = re.compile(r"Start JITDebuggerDLL")
SEGMENTS = (            # a to g as x, y, width, height, then the point
    (2, 0, 8, 2), (10, 2, 2, 8), (10, 12, 2, 8), (2, 20, 8, 2),
    (0, 12, 2, 8), (0, 2, 2, 8), (2, 10, 8, 2), (13, 20, 2, 2))


class Digit(QWidget):
    """The 7-segment display"""

    def __init__(self):
        super().__init__()
        self.segments = 0
        self.setFixedSize(QSize(46, 62))
        self.setAccessibleName("7-segment display")

    def show_segments(self, segments):
        if segments != self.segments:
            self.segments = segments
            self.update()

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#1a0f0e"))
        painter.drawRoundedRect(QRectF(self.rect()), 5, 5)
        painter.translate(8, 9)
        painter.scale(2, 2)
        for i, (x, y, w, h) in enumerate(SEGMENTS):
            painter.setBrush(QColor(
                "#ff4b3a" if self.segments >> i & 1 else "#351a17"))
            painter.drawRoundedRect(QRectF(x, y, w, h), 0.8, 0.8)


class DebugPage(QWidget):
    name, title = "debug", "Debug board"

    def __init__(self):
        super().__init__()
        self.session = None
        self.waiting = []
        self.started_at = None
        self.entered = self.open = False
        self.history = deque(maxlen=50)
        self.place = 0
        self.stack = QStackedWidget()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.stack)
        none = QLabel("No debug board for this model",
                      objectName="soft", wordWrap=True,
                      alignment=Qt.AlignmentFlag.AlignCenter)
        none.setContentsMargins(16, 16, 16, 16)
        self.stack.addWidget(none)
        page = QWidget()
        self.stack.addWidget(page)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 10)
        layout.setSpacing(8)

        self.connect_box = QCheckBox("Connected")
        self.connect_box.clicked.connect(self.connect_board)
        self.status = QLabel(objectName="soft", wordWrap=True)
        about = QPushButton("Help")
        about.clicked.connect(self.explain)
        row = QHBoxLayout()
        row.addWidget(self.connect_box, 1)
        row.addWidget(about)
        layout.addLayout(row)
        layout.addWidget(self.status)
        self.parts = QWidget()
        row = QHBoxLayout(self.parts)
        row.setContentsMargins(0, 4, 0, 4)
        row.setSpacing(14)
        self.digit = Digit()
        row.addWidget(self.digit, 0, Qt.AlignmentFlag.AlignTop)
        self.controls = QGridLayout()
        self.controls.setVerticalSpacing(6)
        self.controls.setColumnStretch(1, 1)
        row.addLayout(self.controls, 1)
        self.switches = []
        self.force = QPushButton("Force button", checkable=True)
        self.force.clicked.connect(self.send_inputs)
        layout.addWidget(self.parts)

        layout.addWidget(QLabel("Crash debugger", objectName="section"))
        self.hint = QLabel(objectName="soft", wordWrap=True)
        layout.addWidget(self.hint)
        self.view = QPlainTextEdit(readOnly=True, maximumBlockCount=5000)
        self.view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.view.setAccessibleName("Crash debugger")
        layout.addWidget(self.view, 1)
        self.command = QLineEdit(placeholderText="Command")
        self.command.setAccessibleName("Command for the crash debugger")
        self.command.returnPressed.connect(self.send_command)
        self.command.installEventFilter(self)
        layout.addWidget(self.command)

        self.flusher = QTimer(self, interval=100, singleShot=True)
        self.flusher.timeout.connect(self.flush)
        self.poll = QTimer(self, interval=400)
        self.poll.timeout.connect(self.ask)
        self.refresh()

    def restyle(self):
        self.digit.update()

    @property
    def board(self):
        return self.session.debug_board if self.session else None

    def show_session(self, session):
        if self.session is session:
            self.refresh()      # the setup may have changed
            return
        if self.session:
            self.session.logged.disconnect(self.add)
            self.session.unfinished.disconnect(self.show_prompt)
            self.session.changed.disconnect(self.refresh)
        self.session = session
        if session:
            session.logged.connect(self.add)
            session.unfinished.connect(self.show_prompt)
            session.changed.connect(self.refresh)
        self.history.clear()
        self.place = 0
        self.started_at = session.started_at if session else None
        self.build_switches()
        self.rebuild()
        self.refresh()

    def build_switches(self):
        while self.controls.count():
            widget = self.controls.takeAt(0).widget()
            if widget is not self.force:
                widget.deleteLater()
        self.switches = []
        for i, switch in enumerate(self.board["switches"]
                                   if self.board else ()):
            box = QCheckBox(switch["name"])
            box.setChecked(bool(self.session.debug_switches >> i & 1))
            box.clicked.connect(self.send_inputs)
            self.controls.addWidget(box, i, 0)
            self.switches.append(box)
        if self.board:
            self.force.setText(self.board["button"]["name"])
            self.force.setChecked(self.session.debug_button)
            self.controls.addWidget(self.force, len(self.switches), 0)

    def refresh(self):
        s = self.session
        self.stack.setCurrentIndex(1 if self.board else 0)
        if not self.board:
            self.poll.stop()
            return
        on = s.machine.debug_board
        self.connect_box.setChecked(on)
        self.parts.setEnabled(on)
        if s.state in (RUNNING, PAUSED) and s.qmp_ready:
            if not self.poll.isActive():
                self.poll.start()
        else:
            self.poll.stop()
            self.digit.show_segments(0)
        self.show_status()
        self.show_prompt()

    def show_status(self):
        s = self.session
        self.status.setVisible(s.machine.debug_board and
                               s.state in (RUNNING, PAUSED, STARTING))
        self.status.setText("Found by the IHU" if s.debug_found
                            else "Not found yet")

    # The board

    def explain(self):
        parts = [*self.board["switches"], self.board["button"]]
        QMessageBox.information(self, "Debug board", "\n\n".join([
            HELP, *(f"{p['name']}: {p['description']}" for p in parts)]))

    def connect_board(self, on):
        self.session.connect_debug_board(on)
        self.refresh()

    def send_inputs(self):
        self.session.set_debug_inputs(
            sum(box.isChecked() << i for i, box in enumerate(self.switches)),
            self.force.isChecked())

    def ask(self):
        if self.isVisible() and self.session.machine.debug_board:
            session = self.session
            session.ask_debug_board(
                lambda segments: self.answered(session, segments))

    def answered(self, session, segments):
        if session is self.session:
            self.digit.show_segments(segments)
            self.show_status()

    # The debugger. It uses the serial port of the log, so its page shows the
    # log from where it starts

    def rebuild(self):
        self.waiting.clear()
        self.entered = self.open = False
        self.view.clear()
        lines = list(self.session.log) if self.session else []
        starts = [i for i, line in enumerate(lines) if ENTERED.search(line)]
        if starts:
            for line in lines[starts[-1]:]:
                self.add(line)
            self.flush()
        self.scroll()

    def scroll(self):
        bar = self.view.verticalScrollBar()
        bar.setValue(bar.maximum())

    def add(self, text):
        lines = text.split("\n")
        if self.entered and any(PROMPT in line for line in lines):
            self.open = True
        if not self.entered:
            for i, line in enumerate(lines):
                if ENTERED.search(line):
                    self.entered = True
                    self.view.clear()
                    lines = lines[i:]
                    break
            else:
                if not self.session.log or len(self.session.log) < len(lines):
                    self.view.clear()
                return
        self.waiting += [line for line in lines if not OTHERS.match(line)]
        if not self.flusher.isActive():
            self.flusher.start()

    def flush(self):
        if self.waiting:
            self.view.appendPlainText("\n".join(self.waiting))
            self.waiting.clear()

    def show_prompt(self):
        s = self.session
        if not self.board:
            return
        if s.started_at != self.started_at:     # Also after a restart
            self.started_at = s.started_at
            self.entered = self.open = False
        # Other programs go on writing to the log after the prompt
        self.open |= self.entered and PROMPT in s.partial
        ready = s.state == RUNNING and self.open
        self.command.setEnabled(ready)
        if ready:
            text = "Waiting for a command"
        elif s.state == OFF or not self.entered:
            text = "Opens when a program crashes"
        else:
            text = "Starting…"
        self.hint.setText(text)

    def send_command(self):
        text = self.command.text()
        if text.strip():
            if text in self.history:
                self.history.remove(text)
            self.history.append(text)
        self.place = len(self.history)
        self.session.type_serial(text + "\r")
        self.command.clear()

    def eventFilter(self, watched, event):
        """Earlier commands with the arrow keys"""
        if event.type() == event.Type.KeyPress and self.history and \
                event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            step = -1 if event.key() == Qt.Key.Key_Up else 1
            self.place = min(max(self.place + step, 0), len(self.history))
            self.command.setText(self.history[self.place]
                                 if self.place < len(self.history) else "")
            return True
        return super().eventFilter(watched, event)
