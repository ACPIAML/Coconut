"""The page that shows memory and registers while the IHU runs."""
import time

from PySide6.QtCore import QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox,
                               QDialog, QDialogButtonBox, QFormLayout,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QListView, QListWidget, QMenu, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout,
                               QWidget)

from . import memory, style
from .session import PAUSED, RUNNING

INTERVAL = 250              # ms between two readings
FADE = 1.5                  # seconds that a changed byte stays marked
START = 0x80000000          # of the kernel's memory
SPACES = ("Virtual", "Physical")


def fixed_font():
    font = QFont(["Cascadia Mono", "Consolas", "DejaVu Sans Mono"])
    font.setStyleHint(QFont.StyleHint.Monospace)
    font.setPointSize(9)
    return font


class MemoryView(QWidget):
    """Rows of bytes. What changes is marked for a moment"""
    moved = Signal()        # shows another part, or has another size

    def __init__(self):
        super().__init__()
        self.setFont(fixed_font())
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Memory")
        metrics = QFontMetrics(self.font())
        self.cell = metrics.horizontalAdvance("0")
        self.line = metrics.height() + 2
        self.setMinimumHeight(self.line * 6)
        self.top = self.cursor = START
        self.digits, self.limit = 8, 1 << 32
        self.data, self.changed_at = {}, {}

    def sizeHint(self):
        return QSize(self.cell * 43, self.line * 16)

    @property
    def columns(self):
        # Address, two spaces, "00 " and one character for each byte
        space = self.width() // self.cell - self.digits - 2
        return 16 if space >= 64 else 8 if space >= 32 else 4

    @property
    def rows(self):
        return max(1, self.height() // self.line)

    @property
    def size_shown(self):
        return self.rows * self.columns

    def set_space(self, physical):
        self.digits, self.limit = (10, 1 << 40) if physical else (8, 1 << 32)
        self.clear()

    def clear(self):
        self.data.clear()
        self.changed_at.clear()
        self.update()

    def go(self, address):
        self.cursor = min(max(address, 0), self.limit - 1)
        self.show_from(self.cursor)

    def show_from(self, address):
        """The first row is aligned, so that columns keep their meaning"""
        last = max(0, self.limit - self.size_shown)
        top = min(max(address, 0), last) // self.columns * self.columns
        if top != self.top:
            self.top = top
            self.moved.emit()
        self.update()

    def set_data(self, pieces):
        now = time.monotonic()
        fresh = {}
        for address, data, _ in pieces:
            if data:
                fresh.update(enumerate(data, address))
        for address, value in fresh.items():
            if self.data.get(address, value) != value:
                self.changed_at[address] = now
        self.changed_at = {a: t for a, t in self.changed_at.items()
                           if now - t < FADE and a in fresh}
        self.data = fresh
        self.update()

    def word(self):
        """The 32 bits at the cursor, or None"""
        start = self.cursor & ~3
        found = [self.data.get(start + i) for i in range(4)]
        return None if None in found else int.from_bytes(found, "little")

    def text(self):
        return "\n".join(self.row_text(self.top + i * self.columns)
                         for i in range(self.rows))

    def row_text(self, start):
        values = [self.data.get(start + i) for i in range(self.columns)]
        return f"{start:0{self.digits}X}  " + "".join(
            "·· " if v is None else f"{v:02X} " for v in values) + "".join(
            " " if v is None else chr(v) if 32 <= v < 127 else "."
            for v in values)

    def paintEvent(self, _):
        painter = QPainter(self)
        colours = style.colours()
        now = time.monotonic()
        ascent = QFontMetrics(self.font()).ascent() + 1
        columns, cell, line = self.columns, self.cell, self.line
        bytes_at = self.digits + 2
        for row in range(self.rows):
            start, y = self.top + row * columns, row * line
            if start >= self.limit:
                break
            for i in range(columns):
                x = (bytes_at + i * 3) * cell
                changed = self.changed_at.get(start + i)
                if changed is not None:
                    mark = QColor(colours["accent"])
                    mark.setAlphaF(0.6 * max(0, 1 - (now - changed) / FADE))
                    painter.fillRect(QRectF(x - 1, y, cell * 2 + 2, line),
                                     mark)
                if start + i == self.cursor:
                    painter.setPen(QColor(colours[
                        "accent" if self.hasFocus() else "soft"]))
                    painter.drawRect(QRectF(x - 2, y, cell * 2 + 3, line - 1))
            text = self.row_text(start)
            painter.setPen(QColor(colours["soft"]))
            painter.drawText(0, y + ascent, text[:bytes_at])
            painter.setPen(QColor(colours["text"]))
            painter.drawText(bytes_at * cell, y + ascent, text[bytes_at:])

    def resizeEvent(self, _):
        self.show_from(self.top)
        self.moved.emit()

    def focusInEvent(self, _):
        self.update()

    def focusOutEvent(self, _):
        self.update()

    def wheelEvent(self, event):
        steps = event.angleDelta().y() / 40
        self.show_from(self.top - int(steps) * self.columns)
        event.accept()

    def pick(self, position):
        column = int(position.x() / self.cell) - self.digits - 2
        row = int(position.y() / self.line)
        if 0 <= column < self.columns * 3 and 0 <= row < self.rows:
            self.cursor = min(self.top + row * self.columns + column // 3,
                              self.limit - 1)
            self.update()

    def mousePressEvent(self, event):
        self.pick(event.position())

    def keyPressEvent(self, event):
        key = Qt.Key
        step = {key.Key_Left: -1, key.Key_Right: 1, key.Key_Up: -self.columns,
                key.Key_Down: self.columns, key.Key_PageUp: -self.size_shown,
                key.Key_PageDown: self.size_shown}.get(event.key())
        if step is None:
            super().keyPressEvent(event)
            return
        self.cursor = min(max(self.cursor + step, 0), self.limit - 1)
        if abs(step) == self.size_shown:
            self.show_from(self.top + step)
        elif self.cursor < self.top:
            self.show_from(self.cursor)
        elif self.cursor >= self.top + self.size_shown:
            self.show_from(self.cursor - self.size_shown + self.columns)
        self.update()


class WatchDialog(QDialog):
    def __init__(self, parent, address, physical):
        super().__init__(parent)
        self.setWindowTitle("Watch an address")
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(placeholderText="Optional")
        self.address = QLineEdit(f"{address:08X}")
        self.space = QComboBox()
        self.space.addItems(SPACES)
        self.space.setCurrentIndex(int(physical))
        self.kind = QComboBox()
        self.kind.addItems(list(memory.TYPES))
        self.kind.setCurrentText("32 bits")
        for name, widget in (("Name", self.name), ("Address", self.address),
                             ("Kind of address", self.space),
                             ("Show as", self.kind)):
            form.addRow(name, widget)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel)
        self.ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.address.textChanged.connect(self.check)

    def check(self):
        self.ok.setEnabled(
            memory.parse_address(self.address.text()) is not None)

    def result_watch(self):
        return {"name": self.name.text().strip(),
                "address": memory.parse_address(self.address.text()),
                "physical": bool(self.space.currentIndex()),
                "type": self.kind.currentText()}


class DebuggerPage(QWidget):
    name, title = "debugger", "Debugger"

    def __init__(self):
        super().__init__()
        self.session = None
        self.pending = 0
        self.round = 0          # answers to older questions are dropped
        self.registers = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 10)
        layout.setSpacing(8)

        row = QHBoxLayout()
        row.addWidget(QLabel("Registers", objectName="section"), 1)
        self.core = QComboBox()
        self.core.setAccessibleName("Processor core")
        self.core.addItem("Core 0")
        self.core.currentIndexChanged.connect(self.restart)
        row.addWidget(self.core)
        layout.addLayout(row)
        self.register_list = QListWidget(
            objectName="values", flow=QListView.Flow.LeftToRight,
            resizeMode=QListView.ResizeMode.Adjust, uniformItemSizes=True)
        self.register_list.setWrapping(True)
        self.register_list.setFont(fixed_font())
        self.register_list.setAccessibleName("Registers")
        self.register_list.setToolTip("Double-click to go to that address")
        self.register_list.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.register_list.itemActivated.connect(self.follow_register)
        self.register_list.viewport().installEventFilter(self)
        layout.addWidget(self.register_list)

        layout.addWidget(QLabel("Memory", objectName="section"))
        row = QHBoxLayout()
        self.address = QLineEdit(f"{START:08X}")
        self.address.setPlaceholderText("Address")
        self.address.setAccessibleName("Address")
        self.address.returnPressed.connect(self.enter_address)
        row.addWidget(self.address, 1)
        self.space = QComboBox()
        self.space.addItems(SPACES)
        self.space.setAccessibleName("Kind of address")
        self.space.currentIndexChanged.connect(self.change_space)
        row.addWidget(self.space)
        layout.addLayout(row)
        self.view = MemoryView()
        self.view.moved.connect(self.view_moved)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self.view_menu)
        layout.addWidget(self.view, 1)
        self.status = QLabel(objectName="soft", wordWrap=True)
        layout.addWidget(self.status)

        row = QHBoxLayout()
        row.addWidget(QLabel("Watched", objectName="section"), 1)
        self.add_button = QPushButton("Add…")
        self.add_button.clicked.connect(lambda: self.add_watch())
        row.addWidget(self.add_button)
        layout.addLayout(row)
        self.table = QTableWidget(0, 2, objectName="values")
        self.table.setAccessibleName("Watched addresses")
        self.table.horizontalHeader().hide()
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch)
        self.table.setShowGrid(False)
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setFixedHeight(110)
        self.table.cellActivated.connect(lambda i, _: self.go_to_watch(i))
        self.table.setContextMenuPolicy(
            Qt.ContextMenuPolicy.ActionsContextMenu)
        for text, keys, action in (
                ("Go to it", None, self.go_to_watch),
                ("Remove", Qt.Key.Key_Delete, self.remove_watch)):
            entry = QAction(text, self.table)
            if keys:
                entry.setShortcut(keys)
                entry.setShortcutContext(
                    Qt.ShortcutContext.WidgetShortcut)
            entry.triggered.connect(lambda _=False, a=action: a())
            self.table.addAction(entry)
        layout.addWidget(self.table)

        self.timer = QTimer(self, interval=INTERVAL)
        self.timer.timeout.connect(self.ask)
        self.show_registers({})
        self.refresh()

    def restyle(self):
        self.view.update()

    @property
    def physical(self):
        return bool(self.space.currentIndex())

    @property
    def watches(self):
        return self.session.machine.watches if self.session else []

    # The session

    def show_session(self, session):
        if self.session is not session:
            if self.session:
                self.session.changed.disconnect(self.refresh)
            self.session = session
            if session:
                session.changed.connect(self.refresh)
            self.core.setCurrentIndex(0)
        self.show_watches()
        self.refresh()

    @property
    def ready(self):
        s = self.session
        return bool(s and s.qmp_ready and not s.task and
                    s.state in (RUNNING, PAUSED))

    def refresh(self):
        self.add_button.setEnabled(bool(self.session))
        if self.ready:
            if not self.timer.isActive():
                self.restart()
                self.status.clear()
                self.session.execute("query-cpus-fast", self.found_cores)
                self.timer.start()
        else:
            self.timer.stop()
            self.restart()
            self.show_registers({})
            for i in range(self.table.rowCount()):
                self.table.item(i, 1).setText("")
            s = self.session
            self.status.setText("The IHU is off" if not s or not s.active
                                else s.task)

    def restart(self):
        """Another part, core or run: what was asked before is of no use"""
        self.round += 1
        self.pending = 0
        self.view.clear()

    def found_cores(self, cores, _):
        count = len(cores or ()) or 1
        if count != self.core.count():
            chosen = min(self.core.currentIndex(), count - 1)
            self.core.blockSignals(True)
            self.core.clear()
            self.core.addItems([f"Core {i}" for i in range(count)])
            self.core.setCurrentIndex(chosen)
            self.core.blockSignals(False)

    def ask(self):
        """The next readings, once the last ones have arrived"""
        if not self.isVisible() or self.pending or not self.ready:
            return
        core = max(0, self.core.currentIndex())
        jobs = [(memory.read_registers, (core,), self.got_registers),
                (memory.read, (self.view.top, self.view.size_shown,
                               self.physical, core), self.got_memory)]
        for i, watch in enumerate(self.watches):
            size, _ = memory.TYPES.get(watch["type"], (4, None))
            jobs.append((memory.read, (watch["address"], size,
                                       watch["physical"], core),
                         lambda *a, i=i, w=watch: self.got_watch(i, w, *a)))
        self.pending = len(jobs)
        for function, arguments, reply in jobs:
            function(self.session, *arguments, self.counted(reply))

    def counted(self, reply):
        asked = self.round

        def done(result, error):
            if asked == self.round:
                self.pending -= 1
                reply(result, error)
        return done

    # Registers

    def show_registers(self, values):
        names = [f"R{i}" for i in range(13)] + ["SP", "LR", "PC", "PSR"]
        if not self.register_list.count():
            self.register_list.addItems(names)
        for i, name in enumerate(names):
            value = values.get(name)
            item = self.register_list.item(i)
            item.setText(f"{name:<3} " + ("········" if value is None
                                          else f"{value:08X}"))
            colour = "accent" if value is not None and \
                self.registers.get(name, value) != value else "text"
            item.setForeground(QColor(style.colours()[colour]))
        self.registers = values
        self.fit_registers()

    def got_registers(self, values, error):
        self.show_registers(values)
        if error:
            # Without them, there is nothing else either
            self.timer.stop()
            self.status.setText("This QEMU build cannot do this yet")

    def fit_registers(self):
        """As high as its rows"""
        size = self.register_list.visualItemRect(self.register_list.item(0))
        across = max(1, self.register_list.viewport().width() //
                     max(1, size.width()))
        rows = -(-self.register_list.count() // across)
        self.register_list.setFixedHeight(rows * size.height() + 10)

    def eventFilter(self, watched, event):
        if event.type() == event.Type.Resize:
            self.fit_registers()
        return super().eventFilter(watched, event)

    def follow_register(self, item):
        name = item.text().split()[0]
        if name in self.registers:
            self.go(self.registers[name], False)

    # Memory

    def go(self, address, physical):
        self.space.setCurrentIndex(int(physical))
        self.address.setText(f"{address:08X}")
        self.view.go(address)

    def enter_address(self):
        address = memory.parse_address(self.address.text())
        if address is None or address >= self.view.limit:
            self.status.setText("Enter a hexadecimal address")
        else:
            self.view.go(address)

    def change_space(self):
        self.view.set_space(self.physical)
        self.view.go(self.view.cursor)
        self.view_moved()

    def view_moved(self):
        """What was read for the old place is dropped, and read again"""
        self.round += 1
        self.pending = 0
        if self.timer.isActive():
            QTimer.singleShot(0, self.ask)

    def got_memory(self, pieces, error):
        if not self.timer.isActive():
            return              # see got_registers()
        self.view.set_data(pieces)
        reasons = {reason for _, data, reason in pieces if not data}
        if error:
            text = error
        elif memory.NOT_MEMORY in reasons:
            text = "Part of this is a device, which is not read"
        elif reasons:
            text = "Part of this is not in use" if len(reasons) < \
                len(pieces) else "Nothing is at this address"
        elif not self.physical and self.view.top < START:
            text = "Of the program that this core is running"
        else:
            text = ""
        self.status.setText(text)

    def view_menu(self, position):
        self.view.pick(position)
        menu = QMenu(self)
        target = self.view.word()
        go = menu.addAction("Go to the address stored here" if target is None
                            else f"Go to {target:08X}, stored here",
                            lambda: self.go(target, False))
        go.setEnabled(target is not None)
        menu.addAction("Watch…", lambda: self.add_watch(self.view.cursor))
        menu.addSeparator()
        menu.addAction("Copy what is shown", lambda: QApplication.clipboard(
            ).setText(self.view.text()))
        menu.exec(self.view.mapToGlobal(position))

    # Watched addresses, which are saved with the machine

    def show_watches(self):
        self.table.setRowCount(len(self.watches))
        for i, watch in enumerate(self.watches):
            place = f"{watch['address']:08X}"
            name = QTableWidgetItem(watch["name"] or place)
            name.setToolTip(f"{SPACES[watch['physical']]} address {place}")
            self.table.setItem(i, 0, name)
            value = QTableWidgetItem("")
            value.setFont(fixed_font())
            self.table.setItem(i, 1, value)

    def got_watch(self, i, watch, pieces, _):
        if i >= len(self.watches) or self.watches[i] is not watch:
            return
        size, _ = memory.TYPES.get(watch["type"], (0, None))
        data = b"".join(piece[1] or b"" for piece in pieces)
        whole = size and len(data) == size
        item = self.table.item(i, 1)
        text = memory.show_value(data, watch["type"]) if whole else \
            next((reason for _, _, reason in pieces if reason), "")
        before = item.data(Qt.ItemDataRole.UserRole)
        item.setText(text)
        item.setToolTip(text)
        item.setData(Qt.ItemDataRole.UserRole, text)
        item.setForeground(QColor(style.colours()[
            "accent" if before not in (None, text) else "text"]))

    def add_watch(self, address=None):
        dialog = WatchDialog(self, self.view.cursor if address is None
                             else address, self.physical)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.watches.append(dialog.result_watch())
            self.save_watches()

    def chosen(self, i=None):
        i = self.table.currentRow() if i is None else i
        return i if 0 <= i < len(self.watches) else None

    def go_to_watch(self, i=None):
        i = self.chosen(i)
        if i is not None:
            self.go(self.watches[i]["address"], self.watches[i]["physical"])

    def remove_watch(self):
        i = self.chosen()
        if i is not None:
            del self.watches[i]
            self.save_watches()

    def save_watches(self):
        self.restart()
        self.show_watches()
        try:
            self.session.library.save(self.session.machine)
        except OSError as error:
            self.session.note.emit(f"Not saved: {error.strerror}")
