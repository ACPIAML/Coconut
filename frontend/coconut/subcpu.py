"""The page with the messages between the IHU and its sub-CPU."""
import time

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFileDialog,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QMenu, QPushButton, QTableView, QToolButton,
                               QVBoxLayout, QWidget)

from . import style
from .debugger import fixed_font
from .messages import (FROM_IHU, KEEP_ALIVE, MESSAGE_BYTES, REFUSED, TO_IHU,
                       describe, matcher, parse_line, parse_message, summary)
from .session import PAUSED, RUNNING, TRAFFIC_LINES

ARROWS = {FROM_IHU: "←", TO_IHU: "→", REFUSED: "✕"}
DIRECTIONS = {FROM_IHU: "From the IHU", TO_IHU: "To the IHU",
              REFUSED: "To the IHU, which refused it"}
# Function calls are numbered, and the others switch the IHU off
NOT_REPLAYED = ("ff", "81")


class Messages(QAbstractTableModel):
    HEADERS = ("Time", "", "Message", "Data")

    def __init__(self):
        super().__init__()
        self.rows = []
        self.font = fixed_font()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, section, orientation, role=0):
        if orientation == Qt.Orientation.Horizontal and \
                role == Qt.ItemDataRole.DisplayRole:
            return self.HEADERS[section]
        return None

    def data(self, index, role=0):
        message, column = self.rows[index.row()], index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return (f"{message.time:.2f}", ARROWS[message.direction],
                    f"{message.code[:2]} {message.code[2:]}",
                    summary(message))[column]
        if role == Qt.ItemDataRole.FontRole and (
                column < 3 or not describe(message)):
            return self.font
        if role == Qt.ItemDataRole.ToolTipRole:
            return "\n".join(filter(None, (
                DIRECTIONS[message.direction], describe(message),
                message.data.hex(" ", -4)[:600])))
        if role == Qt.ItemDataRole.ForegroundRole:
            colour = "bad" if message.direction == REFUSED else \
                "soft" if not column else \
                "accent" if message.direction == TO_IHU else "text"
            return QColor(style.colours()[colour])
        return None

    def set_rows(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def add(self, rows):
        if not rows:
            return
        first = len(self.rows)
        self.beginInsertRows(QModelIndex(), first, first + len(rows) - 1)
        self.rows += rows
        self.endInsertRows()
        extra = len(self.rows) - TRAFFIC_LINES
        if extra > 0:
            self.beginRemoveRows(QModelIndex(), 0, extra - 1)
            del self.rows[:extra]
            self.endRemoveRows()


class SubCpuPage(QWidget):
    name, title = "subcpu", "Sub-CPU"

    def __init__(self):
        super().__init__()
        self.session = None
        self.replay, self.replay_start, self.refused = [], 0, 0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 10)
        layout.setSpacing(8)
        row = QHBoxLayout()
        self.filter = QLineEdit(f"-{KEEP_ALIVE}", clearButtonEnabled=True)
        self.filter.setPlaceholderText("Show only messages with…")
        self.filter.setToolTip("Digits or words. A minus hides messages, "
                               f"such as -{KEEP_ALIVE}")
        self.filter.setAccessibleName("Message filter")
        row.addWidget(self.filter, 1)
        self.clear_button = QPushButton("Clear")
        self.clear_button.clicked.connect(self.clear)
        row.addWidget(self.clear_button)
        self.save_button = QToolButton(toolTip="Save the messages…")
        self.save_button.setAccessibleName("Save the messages")
        self.save_button.clicked.connect(self.save)
        row.addWidget(self.save_button)
        layout.addLayout(row)

        self.model = Messages()
        self.table = QTableView(objectName="values")
        self.table.setModel(self.model)
        self.table.setAccessibleName("Messages")
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setVerticalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(
            self.fontMetrics().height() + 6)
        header = self.table.horizontalHeader()
        header.setHighlightSections(False)
        header.setMinimumSectionSize(20)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft |
                                   Qt.AlignmentFlag.AlignVCenter)
        header.setStretchLastSection(True)
        digit = self.table.fontMetrics().horizontalAdvance("0")
        for i, digits in enumerate((8, 3, 7)):
            header.resizeSection(i, digits * digit + 14)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.table.activated.connect(self.take)
        self.table.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.menu)
        # Stays at the newest message, unless the user has scrolled up
        self.following = True
        bar = self.table.verticalScrollBar()
        bar.valueChanged.connect(self.scrolled)
        bar.rangeChanged.connect(self.follow)
        layout.addWidget(self.table, 1)

        row = QHBoxLayout()
        self.input = QLineEdit(placeholderText="Message, such as a9 85 0d e0")
        self.input.setAccessibleName("Message to the IHU")
        self.input.setToolTip("Command, sub-command and data in hexadecimal. "
                              "Double-click a message above to copy it here")
        self.input.returnPressed.connect(self.send)
        self.input.textChanged.connect(self.refresh)
        row.addWidget(self.input, 1)
        self.send_button = QPushButton("Send")
        self.send_button.clicked.connect(self.send)
        row.addWidget(self.send_button)
        self.replay_button = QPushButton("Replay…")
        self.replay_button.setToolTip(
            "Send the messages to the IHU of a saved file again")
        self.replay_button.clicked.connect(self.toggle_replay)
        row.addWidget(self.replay_button)
        layout.addLayout(row)
        self.status = QLabel(objectName="soft", wordWrap=True)
        layout.addWidget(self.status)

        self.typing = QTimer(self, interval=250, singleShot=True)
        self.typing.timeout.connect(self.rebuild)
        self.filter.textChanged.connect(lambda: self.typing.start())
        self.replay_timer = QTimer(self, interval=10)
        self.replay_timer.timeout.connect(self.send_due)
        self.restyle()
        self.refresh()

    def restyle(self):
        self.save_button.setIcon(style.icon("save"))
        self.table.viewport().update()

    # The session

    def show_session(self, session):
        if self.session is session:
            return
        self.stop_replay()
        if self.session:
            self.session.talked.disconnect(self.add)
            self.session.changed.disconnect(self.refresh)
        self.session = session
        if session:
            session.talked.connect(self.add)
            session.changed.connect(self.refresh)
        self.status.clear()
        self.rebuild()
        self.refresh()

    @property
    def ready(self):
        s = self.session
        return bool(s and s.qmp_ready and not s.task and s.state == RUNNING
                    and not s.traffic_missing)

    def refresh(self):
        s = self.session
        self.send_button.setEnabled(
            self.ready and parse_message(self.input.text()) is not None)
        self.replay_button.setEnabled(self.ready or bool(self.replay))
        self.clear_button.setEnabled(bool(s and s.traffic))
        if s and s.traffic_missing:
            self.status.setText("This QEMU build cannot do this yet")
        if self.model.rows and s and not s.traffic:
            self.model.set_rows([])     # It has started again
        if self.replay and not (s and s.state in (RUNNING, PAUSED)):
            self.stop_replay()

    def add(self, messages):
        fits = matcher(self.filter.text())
        self.model.add([m for m in messages if fits(m)])
        self.clear_button.setEnabled(True)

    def scrolled(self, value):
        self.following = value >= self.table.verticalScrollBar().maximum()

    def follow(self, _, maximum):
        if self.following:
            self.table.verticalScrollBar().setValue(maximum)

    def rebuild(self):
        fits = matcher(self.filter.text())
        self.model.set_rows([m for m in self.session.traffic if fits(m)]
                            if self.session else [])
        self.following = True
        self.table.scrollToBottom()

    def clear(self):
        if self.session:
            self.session.traffic.clear()
            self.rebuild()
            self.refresh()

    # Chosen messages

    def chosen(self):
        return [self.model.rows[index.row()] for index in sorted(
            self.table.selectionModel().selectedRows(),
            key=lambda index: index.row())]

    def take(self, index):
        self.input.setText(self.model.rows[index.row()].text)

    def menu(self, position):
        chosen = self.chosen()
        if not chosen:
            return
        menu = QMenu(self)
        code = chosen[0].code
        shown = f"{code[:2]} {code[2:]}"
        menu.addAction("Edit and send…", lambda: (
            self.input.setText(chosen[0].text), self.input.setFocus()))
        menu.addAction("Copy", lambda: QApplication.clipboard().setText(
            "\n".join(m.line() for m in chosen)))
        menu.addSeparator()
        menu.addAction(f"Show only {shown}",
                       lambda: self.filter.setText(code))
        menu.addAction(f"Hide {shown}", lambda: self.filter.setText(
            f"{self.filter.text()} -{code}".strip()))
        menu.exec(self.table.viewport().mapToGlobal(position))

    # Sending

    def send(self):
        text = parse_message(self.input.text())
        if text and self.ready:
            self.status.clear()
            self.session.send_message(text, self.sent)

    def sent(self, _, error):
        if error:
            self.status.setText(f"Not sent: {error}")

    def toggle_replay(self):
        if self.replay:
            self.stop_replay("Stopped")
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "Replay messages", "", "Messages (*.txt *.log);;All (*)")
        if not path:
            return
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                self.start_replay(filter(None, map(parse_line, f)))
        except OSError as error:
            self.status.setText(f"Not opened: {error.strerror}")

    def start_replay(self, messages):
        messages = [m for m in messages if m.direction == TO_IHU and
                    m.code[:2] not in NOT_REPLAYED and
                    len(m.text) <= MESSAGE_BYTES * 2]
        if not messages or not self.ready:
            self.status.setText("There is no message to the IHU in this file"
                                if self.ready else "The IHU is not running")
            return
        self.refused, self.replay_total = 0, len(messages)
        self.replay_first = messages[0].time
        self.replay = messages[::-1]
        self.replay_start = time.monotonic()
        self.replay_button.setText("Stop")
        self.replay_timer.start()
        self.send_due()

    def send_due(self):
        """What it is time for. The gaps are those of the recording"""
        now = time.monotonic()
        if not self.ready:              # Paused: go on where it was
            self.replay_start += self.replay_timer.interval() / 1000
            return
        while self.replay and self.replay[-1].time - self.replay_first <= \
                now - self.replay_start:
            self.session.send_message(self.replay.pop().text, self.replayed)
        done = self.replay_total - len(self.replay)
        self.status.setText(f"Message {done} of {self.replay_total}")
        if not self.replay:
            self.stop_replay(f"Replayed {self.replay_total} messages")

    def replayed(self, _, error):
        if error:
            self.refused += 1
            self.status.setText(f"{self.refused} not sent: {error}")

    def stop_replay(self, text=None):
        self.replay = []
        self.replay_timer.stop()
        self.replay_button.setText("Replay…")
        if text:
            self.status.setText(text)
            self.refresh()

    def save(self):
        if not self.session:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Save the messages",
            f"{self.session.machine.id}-messages.txt", "Messages (*.txt)")
        if path:
            try:
                with open(path, "w", encoding="utf-8") as f:
                    f.writelines(m.line() + "\n"
                                 for m in self.session.traffic)
            except OSError as error:
                self.session.note.emit(f"Not saved: {error.strerror}")
