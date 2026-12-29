"""The window that shows programs, memory and registers, also while the IHU runs,
and how it got to where it is when it is paused."""
import time

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QAction, QColor, QFont, QFontMetrics, QKeySequence,
                           QPainter, QShortcut)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox,
                               QComboBox, QDialog, QDialogButtonBox,
                               QFormLayout, QFrame, QHBoxLayout, QHeaderView,
                               QLabel, QLineEdit, QListView, QListWidget,
                               QListWidgetItem, QMenu, QPushButton, QSpinBox,
                               QSplitter, QStackedWidget, QTabBar, QTableWidget,
                               QTableWidgetItem, QToolButton, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from . import memory, style
from .execution import KINDS, Problem, capital
from .log import Console
from .session import PAUSED, RUNNING

INTERVAL = 250              # ms between two readings
PROGRAMS_INTERVAL = 1000    # the same, of the list of programs
FADE = 1.5                  # seconds that a changed byte stays marked
START = 0x80000000          # of the kernel's memory
NOT_RUNNING = "This program does not run"
SPACES = ("Virtual", "Physical")    # and then the programs
CODE_BEFORE, CODE_SHOWN = 8, 40     # instructions
REGISTERS = [f"R{i}" for i in range(13)] + ["SP", "LR", "PC"]


class SpaceBox(QComboBox):
    """Whose addresses are meant"""

    def __init__(self):
        super().__init__()
        self.setAccessibleName("Kind of address")
        self.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(10)
        self.addItems(SPACES)
        self.setItemData(0, "Of the program that the core has in place",
                         Qt.ItemDataRole.ToolTipRole)

    @property
    def physical(self):
        return self.currentIndex() == 1

    @property
    def process(self):
        """The name of a program, or an empty text"""
        return self.currentText() if self.currentIndex() > 1 else ""

    def set_programs(self, names):
        names = sorted(set(names), key=str.lower)
        chosen = self.process
        if chosen and chosen not in names:
            names.append(chosen)        # It can come back
        if names == [self.itemText(i) for i in range(2, self.count())]:
            return
        self.blockSignals(True)
        while self.count() > 2:
            self.removeItem(2)
        self.addItems(names)
        if chosen:
            self.setCurrentText(chosen)
        self.blockSignals(False)

    def choose(self, physical=False, process=""):
        if process and self.findText(process) < 0:
            self.addItem(process)
        self.setCurrentIndex(self.findText(process) if process
                             else int(physical))


class ProgramsDialog(QDialog):
    """All programs and their modules, for as long as it is open"""
    chosen = Signal(int, str)       # address and program

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Programs")
        self.resize(560, 620)
        self.shown = None
        layout = QVBoxLayout(self)
        self.filter = QLineEdit(placeholderText="Show only names with…",
                                clearButtonEnabled=True)
        self.filter.setAccessibleName("Name filter")
        self.filter.textChanged.connect(self.show_matching)
        layout.addWidget(self.filter)
        self.tree = QTreeWidget(uniformRowHeights=True)
        self.tree.setAccessibleName("Programs and modules")
        self.tree.setToolTip("Double-click to go to its memory")
        self.tree.setHeaderLabels(["Name", "Address", "Size", "Process ID"])
        self.tree.setExpandsOnDoubleClick(False)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch)
        self.tree.itemActivated.connect(self.activate)
        layout.addWidget(self.tree)

    def set_processes(self, processes):
        entries = [(p.name, p.base, p.size, p.id,
                    [(m.name, m.base, m.size) for m in p.modules])
                   for p in processes]
        if entries == self.shown:
            return
        opened = {self.tree.topLevelItem(i).text(3)
                  for i in range(self.tree.topLevelItemCount())
                  if self.tree.topLevelItem(i).isExpanded()} \
            if not self.filter.text() else set()
        place = self.tree.verticalScrollBar().value()
        self.shown = entries
        self.tree.clear()
        for name, base, size, number, modules in entries:
            top = self.entry(name, base, size, name)
            top.setText(3, f"{number:08X}")
            top.addChildren([self.entry(*module, name)
                             for module in modules])
            self.tree.addTopLevelItem(top)
            top.setExpanded(top.text(3) in opened)
        self.show_matching()
        self.tree.verticalScrollBar().setValue(place)

    @staticmethod
    def entry(name, base, size, process):
        item = QTreeWidgetItem([name, f"{base:08X}", f"{size:X}"])
        item.setData(0, Qt.ItemDataRole.UserRole, (base, process))
        for column in (1, 2, 3):
            item.setFont(column, fixed_font())
            item.setTextAlignment(column, Qt.AlignmentFlag.AlignRight |
                                  Qt.AlignmentFlag.AlignVCenter)
        return item

    def show_matching(self):
        """A program is shown with all its modules, or with those that match"""
        wanted = self.filter.text().strip().lower()
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            whole = wanted in top.text(0).lower()
            some = False
            for j in range(top.childCount()):
                fits = wanted in top.child(j).text(0).lower()
                some = some or fits
                top.child(j).setHidden(not whole and not fits)
            top.setHidden(not whole and not some)
            if wanted:
                top.setExpanded(some and not whole)

    def activate(self, item):
        self.chosen.emit(*item.data(0, Qt.ItemDataRole.UserRole))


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
        self.setMinimumHeight(self.line * 4)
        self.top = self.cursor = START
        self.digits, self.limit = 8, 1 << 32
        self.data, self.changed_at = {}, {}

    def sizeHint(self):
        return QSize(self.cell * 43, self.line * 10)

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
    def __init__(self, parent, address, space):
        super().__init__(parent)
        self.setWindowTitle("Watch an address")
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(placeholderText="Optional")
        self.address = QLineEdit(f"{address:08X}")
        self.space = SpaceBox()
        self.space.set_programs(space.itemText(i)
                                for i in range(2, space.count()))
        self.space.choose(space.physical, space.process)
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
        watch = {"name": self.name.text().strip(),
                 "address": memory.parse_address(self.address.text()),
                 "physical": self.space.physical,
                 "type": self.kind.currentText()}
        if self.space.process:
            watch["process"] = self.space.process
        return watch


class BreakpointDialog(QDialog):
    """For a new one, or to change one"""

    def __init__(self, parent, programs, place="", entry=None):
        super().__init__(parent)
        self.setWindowTitle("Breakpoint")
        self.setMinimumWidth(420)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.place = QLineEdit(entry["label"] if entry else place)
        self.place.setPlaceholderText("Such as coredll!CreateFileW")
        self.place.setEnabled(not entry)
        self.kind = QComboBox()
        for kind, text in KINDS.items():
            self.kind.addItem(text, kind)
        self.size = QSpinBox(minimum=1, maximum=4096, value=4,
                             suffix=" bytes")
        self.program = QComboBox()
        self.program.addItems(["Any program", *programs])
        self.condition = QLineEdit(placeholderText="Such as r0 == 5")
        self.condition.setToolTip("Registers, numbers in hexadecimal, and "
                                  "[address] for what is stored there")
        self.go_on = QCheckBox("Only write a line in the log")
        for name, widget in (("Place", self.place), ("Stop when it", self.kind),
                             ("Size", self.size), ("In", self.program),
                             ("Only if", self.condition), ("", self.go_on)):
            form.addRow(name, widget)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel)
        self.ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        if entry:
            self.kind.setCurrentIndex(self.kind.findData(entry["kind"]))
            self.size.setValue(entry["size"] if entry["kind"] != "x" else 4)
            if entry["process"]:
                if self.program.findText(entry["process"]) < 0:
                    self.program.addItem(entry["process"])
                self.program.setCurrentText(entry["process"])
            self.condition.setText(entry.get("condition", ""))
            self.go_on.setChecked(bool(entry.get("go_on")))
        self.kind.currentIndexChanged.connect(self.check)
        self.place.textChanged.connect(self.check)
        self.check()

    def check(self):
        self.size.setEnabled(self.kind.currentData() != "x")
        self.ok.setEnabled(bool(self.place.text().strip()))

    @property
    def process(self):
        return self.program.currentText() if self.program.currentIndex() \
            else ""

    def command(self):
        """The one that does the same in the console"""
        kind = self.kind.currentData()
        text = f"b {self.place.text().strip()}" if kind == "x" else \
            f"w {self.place.text().strip()} {self.size.value()} " + \
            {"a": "rw"}.get(kind, kind)
        if self.process:
            text += f" in {self.process}"
        if condition := self.condition.text().strip():
            text += f" if {condition}"
        return text + " log" * self.go_on.isChecked()

    def change(self, entry):
        entry.update(kind=self.kind.currentData(), process=self.process,
                     size=1 if self.kind.currentData() == "x"
                     else self.size.value(),
                     condition=self.condition.text().strip(),
                     go_on=self.go_on.isChecked())


def card(name, *parts, head=()):
    """A part of the window, with its name above it"""
    frame = QFrame(objectName="panel")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(14, 10, 14, 12)
    layout.setSpacing(8)
    row = QHBoxLayout()
    row.setSpacing(6)
    row.addWidget(QLabel(name, objectName="section"))
    row.addStretch()
    for widget in head:
        row.addWidget(widget)
    layout.addLayout(row)
    for part in parts:
        layout.addWidget(part)
    return frame


class DebuggerWindow(QWidget):
    shown = Signal(bool)

    def __init__(self):
        super().__init__(objectName="debugger")
        self.setWindowTitle("Debugger")
        self.setMinimumSize(820, 600)
        self.resize(1240, 860)
        self.session = None
        self.pending = 0
        self.round = 0          # answers to older questions are dropped
        self.registers = {}
        self.seen = self.running = None     # what the core does, as Process
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 12)
        layout.setSpacing(8)

        row = QHBoxLayout()
        row.setSpacing(4)
        self.ways = {}
        for way, text in (("pause", ""),
                          ("into", "Step one instruction (F11)"),
                          ("over", "Step over a call (F10)"),
                          ("out", "Run until this function returns "
                                  "(Shift+F11)")):
            button = QToolButton(toolTip=text)
            button.setIconSize(QSize(20, 20))
            button.setAccessibleName(text)
            button.clicked.connect(lambda _=False, w=way: self.step(w))
            row.addWidget(button)
            self.ways[way] = button
        row.addSpacing(8)
        self.state = QLabel(objectName="soft")
        row.addWidget(self.state, 1)
        self.programs_button = QPushButton("Programs…")
        self.programs_button.clicked.connect(self.show_programs)
        row.addWidget(self.programs_button)
        self.core = QComboBox()
        self.core.setAccessibleName("Processor core")
        self.core.addItem("Core 0")
        self.core.currentIndexChanged.connect(self.choose_core)
        row.addWidget(self.core)
        layout.addLayout(row)

        self.calls = self.values_list("Call stack")
        self.calls.itemClicked.connect(self.choose_frame)
        self.calls.itemActivated.connect(self.choose_frame)
        self.code = self.values_list("Code")
        self.code.setFont(fixed_font())
        self.code_hint = QLabel("Pause to see the code", objectName="soft",
                                alignment=Qt.AlignmentFlag.AlignCenter)
        self.code_pages = QStackedWidget()
        self.code_pages.addWidget(self.code_hint)
        self.code_pages.addWidget(self.code)
        self.code.setToolTip("Double-click to set or remove a breakpoint")
        self.code.itemActivated.connect(lambda _: self.toggle_breakpoint())
        self.stops = self.values_list("Breakpoints")
        self.stops.itemActivated.connect(lambda _: self.change_breakpoint())
        self.stops.itemChanged.connect(self.switch_breakpoint)
        self.stops.setContextMenuPolicy(
            Qt.ContextMenuPolicy.ActionsContextMenu)
        self.actions_for(self.stops, (
            ("Change…", None, self.change_breakpoint),
            ("Remove", Qt.Key.Key_Delete, self.remove_breakpoint)))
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
        self.table.cellActivated.connect(lambda i, _: self.go_to_watch(i))
        self.table.setContextMenuPolicy(
            Qt.ContextMenuPolicy.ActionsContextMenu)
        self.actions_for(self.table, (
            ("Go to it", None, self.go_to_watch),
            ("Remove", Qt.Key.Key_Delete, self.remove_watch)))
        self.console = Console()
        self.console.place_chosen.connect(
            lambda address, program: self.go(address, False, program))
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
        self.where = QLabel(objectName="soft", wordWrap=True)
        self.where.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        self.address = QLineEdit(f"{START:08X}")
        self.address.setPlaceholderText("Address")
        self.address.setToolTip("Hexadecimal, or a name such as "
                                "coredll.dll + 1234")
        self.address.setAccessibleName("Address")
        self.address.returnPressed.connect(self.enter_address)
        row.addWidget(self.address, 1)
        self.space = SpaceBox()
        self.space.currentIndexChanged.connect(self.change_space)
        self.view = MemoryView()
        self.view.moved.connect(self.view_moved)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self.view_menu)
        self.status = QLabel(objectName="soft", wordWrap=True)

        # Left: what runs, and the console. Right: its state
        self.columns = QSplitter(Qt.Orientation.Horizontal,
                                 childrenCollapsible=False, handleWidth=10)
        self.left = QSplitter(Qt.Orientation.Vertical,
                              childrenCollapsible=False, handleWidth=10)
        self.left.addWidget(card("Code", self.code_pages))
        self.left.addWidget(card(
            "Console", self.console,
            head=(self.console.filter, self.console.save_button)))
        self.right = QSplitter(Qt.Orientation.Vertical,
                               childrenCollapsible=False, handleWidth=10)
        registers = card("Registers", self.register_list, self.where)
        registers.layout().addStretch()
        self.right.addWidget(registers)
        self.right.addWidget(self.build_lists())
        self.right.addWidget(card("Memory", self.view, self.status,
                                  head=(self.address, self.space)))
        self.view.parentWidget().layout().setStretch(1, 1)
        self.columns.addWidget(self.left)
        self.columns.addWidget(self.right)
        self.columns.setSizes([720, 480])
        self.columns.setStretchFactor(0, 3)
        self.columns.setStretchFactor(1, 2)
        self.left.setSizes([400, 400])
        self.right.setSizes([190, 270, 330])
        self.right.setStretchFactor(2, 1)
        layout.addWidget(self.columns, 1)

        for keys, action in (("F6", lambda: self.step("pause")),
                             ("F9", self.toggle_breakpoint),
                             ("F10", lambda: self.step("over")),
                             ("F11", lambda: self.step("into")),
                             ("Shift+F11", lambda: self.step("out")),
                             ("Ctrl+L", self.console.line.setFocus),
                             ("Ctrl+M", self.close)):
            QShortcut(QKeySequence(keys), self, activated=action)
        self.timer = QTimer(self, interval=INTERVAL)
        self.timer.timeout.connect(self.ask)
        self.programs_timer = QTimer(self, interval=PROGRAMS_INTERVAL)
        self.programs_timer.timeout.connect(self.ask_programs)
        self.programs = ProgramsDialog(self)
        self.programs.chosen.connect(
            lambda address, process: self.go(address, False, process))
        self.show_registers({})
        self.change_part(0)
        self.restyle()
        self.refresh()

    def build_lists(self):
        """Lists that share one place"""
        frame = QFrame(objectName="panel")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(14, 2, 14, 12)
        row = QHBoxLayout()
        self.parts = QTabBar(objectName="tabs", expanding=False,
                             drawBase=False)
        self.parts.setElideMode(Qt.TextElideMode.ElideNone)
        self.parts.setAccessibleName("Part of the debugger")
        row.addWidget(self.parts, 1)
        self.add_button = QPushButton("Add…")
        self.add_button.clicked.connect(self.add)
        row.addWidget(self.add_button)
        layout.addLayout(row)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)
        for text, part in (("Call stack", self.calls),
                           ("Breakpoints", self.stops),
                           ("Watched", self.table)):
            self.parts.addTab(text)
            self.stack.addWidget(part)
        self.parts.currentChanged.connect(self.change_part)
        return frame

    def place(self):
        """Where it is, to be saved"""
        return {"geometry": bytes(self.saveGeometry().toBase64()).decode(),
                "sizes": [s.sizes() for s in (self.columns, self.left,
                                              self.right)]}

    def set_place(self, saved):
        self.restoreGeometry(QByteArray.fromBase64(
            saved["geometry"].encode()))
        for splitter, sizes in zip((self.columns, self.left, self.right),
                                   saved["sizes"]):
            splitter.setSizes(sizes)

    def showEvent(self, event):
        super().showEvent(event)
        self.shown.emit(True)

    def closeEvent(self, event):
        super().closeEvent(event)
        self.shown.emit(False)

    @staticmethod
    def values_list(name):
        part = QListWidget(objectName="values", uniformItemSizes=True)
        part.setAccessibleName(name)
        return part

    @staticmethod
    def actions_for(part, actions):
        for text, keys, action in actions:
            entry = QAction(text, part)
            if keys:
                entry.setShortcut(keys)
                entry.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
            entry.triggered.connect(lambda _=False, a=action: a())
            part.addAction(entry)

    def restyle(self):
        self.view.update()
        self.console.restyle()
        for way, button in self.ways.items():
            button.setIcon(style.icon(way))
        self.show_state()
        self.show_code()

    @property
    def debugger(self):
        return self.session and self.session.debugger

    @property
    def windows(self):
        """ce.Windows, while the IHU runs"""
        return self.session.debugger.windows if self.ready else None

    @property
    def physical(self):
        return self.space.physical

    @property
    def process(self):
        """The Process whose memory is shown, or None"""
        if self.space.process:
            return self.windows and self.windows.named(self.space.process)
        return self.seen

    @property
    def watches(self):
        return self.session.machine.watches if self.session else []

    # The session

    def show_session(self, session):
        if self.session is not session:
            if self.session:
                self.session.changed.disconnect(self.refresh)
                for signal, slot in self.signals(self.debugger):
                    signal.disconnect(slot)
            self.session = session
            if session:
                session.changed.connect(self.refresh)
                for signal, slot in self.signals(self.debugger):
                    signal.connect(slot)
            self.core.blockSignals(True)
            self.core.setCurrentIndex(0)
            self.core.blockSignals(False)
            self.show_stop()
        self.console.show_session(session)
        self.setWindowTitle(f"{session.machine.name} – Debugger" if session
                            else "Debugger")
        self.show_watches()
        self.show_breakpoints()
        self.refresh()

    def signals(self, debugger):
        return ((debugger.changed, self.show_breakpoints),
                (debugger.stopped, self.show_stop),
                (debugger.resumed, self.show_stop),
                (debugger.programs_known, self.got_programs))

    @property
    def ready(self):
        s = self.session
        return bool(s and s.qmp_ready and not s.task and
                    s.state in (RUNNING, PAUSED))

    def refresh(self):
        self.add_button.setEnabled(bool(self.session))
        self.show_state()
        if self.ready:
            if not self.timer.isActive():
                self.restart()
                self.status.clear()
                self.session.execute("query-cpus-fast", self.found_cores)
                self.timer.start()
                self.programs_timer.start()
        else:
            self.timer.stop()
            self.programs_timer.stop()
            self.seen = self.running = None
            self.space.set_programs([])
            self.programs.set_processes([])
            self.show_where()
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
        jobs = [(memory.read_registers, (core,), self.got_registers, None)]
        jobs += self.reading(self.view.top, self.view.size_shown,
                             self.physical, core, self.space.process,
                             self.got_memory)
        for i, watch in enumerate(self.watches):
            size, _ = memory.TYPES.get(watch["type"], (4, None))
            jobs += self.reading(
                watch["address"], size, watch["physical"], core,
                watch.get("process"),
                lambda *a, i=i, w=watch: self.got_watch(i, w, *a))
        self.pending = len(jobs) + 1
        looked = self.counted(self.got_core)
        # Just before the registers, so that both are of the same moment
        self.windows.look(core, lambda found: looked(found, None))
        for function, arguments, reply, table in jobs:
            more = {} if table is None else {"table": table}
            function(self.session, *arguments, self.counted(reply), **more)

    def reading(self, address, size, physical, core, process, reply):
        """The job to read this, or none if that program does not run"""
        table = None
        if process:
            found = self.windows.named(process)
            if not found or found.table is None:
                reply([(address, None, NOT_RUNNING)], None)
                return []
            # That of the kernel has none of the memory of programs
            table = found.table
        return [(memory.read, (address, size, physical, core), reply, table)]

    # Programs

    def ask_programs(self):
        if (self.isVisible() or self.programs.isVisible()) and self.ready:
            if self.windows.busy:       # Show what is known so far
                self.got_programs()
            else:
                self.debugger.refresh()

    def got_programs(self):
        if self.windows:
            self.space.set_programs(p.name for p in self.windows.processes)
            self.programs.set_processes(self.windows.processes)

    def show_programs(self):
        self.programs.show()
        self.programs.raise_()
        self.programs.activateWindow()
        self.ask_programs()

    def got_core(self, found, _):
        self.seen, self.running = found

    def name_of(self, address):
        return self.debugger.describe(address, self.seen) if self.windows \
            else ""

    def show_where(self):
        """The program that runs, and the names of where it is"""
        parts = [self.running.name] if self.running else []
        for name in ("PC", "LR"):
            place = self.name_of(self.registers.get(name, 0))
            if parts and place:
                parts.append(f"{name} {place}")
        # Always two lines, so that nothing below it moves
        self.where.setText("\n".join((parts[0] if parts else "",
                                      "  ·  ".join(parts[1:]))))

    def counted(self, reply):
        asked = self.round

        def done(result, error):
            if asked == self.round:
                self.pending -= 1
                reply(result, error)
        return done

    # Registers

    def show_registers(self, values):
        names = REGISTERS + ["PSR"]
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
            item.setToolTip(self.name_of(value or 0) or
                            "Double-click to go to that address")
        self.registers = values
        self.fit_registers()

    def got_registers(self, values, error):
        if self.debugger.paused and not error:
            # Of the function that is chosen
            context = self.debugger.context
            frames = context.frames
            regs = frames[self.debugger.frame].regs if frames else \
                context.regs
            values = {**dict(zip(REGISTERS, regs)), "PSR": context.psr}
        self.show_registers(values)
        self.show_where()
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

    def go(self, address, physical, process=""):
        self.space.choose(physical, process)
        self.address.setText(f"{address:08X}")
        self.view.go(address)

    def enter_address(self):
        text = self.address.text()
        address = memory.parse_address(text)
        if address is None and self.windows and not self.physical:
            address = self.windows.parse(text, self.process)
        if address is None or address >= self.view.limit:
            self.status.setText("Enter a hexadecimal address, or the name of "
                                "a module")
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
            QTimer.singleShot(0, self, self.ask)

    def got_memory(self, pieces, error):
        if not self.timer.isActive():
            return              # see got_registers()
        self.view.set_data(pieces)
        reasons = {reason for _, data, reason in pieces if not data}
        if error:
            text = error
        elif NOT_RUNNING in reasons:
            text = NOT_RUNNING
        elif memory.NOT_MEMORY in reasons:
            text = "Part of this is a device, which is not read"
        elif reasons:
            text = "Part of this is not in use" if len(reasons) < \
                len(pieces) else "Nothing is at this address"
        elif self.physical:
            text = ""
        else:
            text = self.describe_cursor()
        self.status.setText(text)

    def describe_cursor(self):
        address, process = self.view.cursor, self.process
        parts = [process.name] if process and address < START else []
        if place := self.debugger.describe(address, process):
            parts.append(place)
        return "  ·  ".join(parts)

    def view_menu(self, position):
        self.view.pick(position)
        menu = QMenu(self)
        target = self.view.word()
        go = menu.addAction("Go to the address stored here" if target is None
                            else f"Go to {target:08X}, stored here",
                            lambda: self.go(target, False, self.space.process))
        go.setEnabled(target is not None)
        menu.addAction("Watch…", lambda: self.add_watch(self.view.cursor))
        stop = menu.addAction(
            "Stop when this changes",
            lambda: self.enter(f"w {self.view.cursor:X} 4 w"))
        stop.setEnabled(bool(self.ready and not self.physical))
        stop = menu.addAction("Set or remove a breakpoint for code here",
                              lambda: self.toggle_at(self.view.cursor & ~3))
        stop.setEnabled(bool(self.ready and not self.physical))
        menu.addSeparator()
        menu.addAction("Copy what is shown", lambda: QApplication.clipboard(
            ).setText(self.view.text()))
        menu.exec(self.view.mapToGlobal(position))

    # Stopping and what is known then

    def show_state(self):
        """What the buttons can do now"""
        d = self.debugger
        paused = bool(self.ready and self.session.state == PAUSED)
        still = bool(paused and d.paused)
        self.ways["pause"].setEnabled(self.ready)
        self.ways["pause"].setIcon(style.icon("start" if paused else "pause"))
        text = "Go on (F6)" if paused else "Pause (F6)"
        self.ways["pause"].setToolTip(text)
        self.ways["pause"].setAccessibleName(text)
        for way in ("into", "over", "out"):
            self.ways[way].setEnabled(still)
        self.state.setText(
            "The IHU is off" if not self.session or not self.session.active
            else self.session.task or (
                capital(d.context.title) if still else
                self.session.state_name))

    def step(self, way):
        """One of the buttons, or its key"""
        d = self.debugger
        if not self.ready:
            return
        try:
            if way == "pause":
                self.session.toggle_pause()
            elif self.session.state == PAUSED:
                {"into": d.step, "over": d.step_over,
                 "out": d.step_out}[way]()
        except Problem as problem:
            self.state.setText(str(problem))

    def show_stop(self):
        """It has stopped somewhere else, or goes on"""
        d = self.debugger
        self.show_state()
        self.calls.clear()
        if d and d.paused:
            self.core.blockSignals(True)
            if 0 <= d.context.core < self.core.count():
                self.core.setCurrentIndex(d.context.core)
            self.core.blockSignals(False)
            for i, frame in enumerate(d.context.frames):
                text = d.frame_text(frame)
                item = QListWidgetItem(
                    # Spaces that are as wide as a digit
                    f"{i:\u2007>2}  {text}" + (f"  ({frame.entered})"
                                      if frame.entered else ""))
                item.setToolTip(f"{text}\nAddress {frame.pc:08X}, stack "
                                f"{frame.sp:08X}")
                self.calls.addItem(item)
            self.calls.setCurrentRow(d.frame)
            self.restart()
        self.show_code()

    def choose_core(self):
        if self.debugger and self.debugger.paused:
            self.debugger.choose_core(self.core.currentIndex())
        self.restart()

    def choose_frame(self, item):
        d = self.debugger
        row = self.calls.row(item)
        if d and d.paused and row != d.frame:
            # The list is made anew, which must not happen during its signal
            QTimer.singleShot(
                0, self, lambda: d.paused and d.choose_frame(row))

    def show_code(self):
        """The instructions around the place that is chosen"""
        d = self.debugger
        if not d or not d.paused or not d.context.frames:
            self.code.clear()
            self.code_pages.setCurrentWidget(self.code_hint)
            return
        self.code_pages.setCurrentWidget(self.code)
        frame = d.context.frames[d.frame]

        def work():
            _, _, function = yield from d.learn(frame.look_at, frame.process)
            module = d.windows.find(frame.look_at, frame.process)
            start = frame.pc - CODE_BEFORE * 4
            if module and function:
                start = max(start, module.base + function.start)
            data = yield start, CODE_SHOWN * 4
            if not data:            # Up to the next page
                data = yield start, 0x1000 - start % 0x1000
            return (yield from d.show_code(start, data, frame.process)) \
                if data else []

        def show(rows):
            self.code.clear()
            if isinstance(rows, Problem):
                return
            colours = style.colours()
            for row, _ in rows:
                address = row[0]
                found = d.at(address, frame.process)
                here = address == frame.pc
                item = QListWidgetItem(
                    f"{'●' if found else ' '}{'▸' if here else ' '} " +
                    d.show_line(*row))
                item.setData(Qt.ItemDataRole.UserRole, address)
                if found:
                    item.setForeground(QColor(colours["bad"]))
                elif here:
                    item.setForeground(QColor(colours["accent"]))
                self.code.addItem(item)
                if here:
                    self.code.setCurrentItem(item)
            self.code.scrollToItem(self.code.currentItem(),
                                   QAbstractItemView.ScrollHint
                                   .PositionAtCenter)

        d.run(work(), show, frame.process, max(d.context.core, 0))

    # Breakpoints

    def enter(self, command):
        """What it has to say is in the console"""
        self.console.command(command)

    def change_part(self, i):
        self.stack.setCurrentIndex(i)
        self.add_button.setVisible(i > 0)

    def add(self):
        if self.stack.currentWidget() is self.table:
            self.add_watch()
        else:
            self.add_breakpoint()

    def program_names(self):
        return [self.space.itemText(i) for i in range(2, self.space.count())]

    def add_breakpoint(self):
        if not self.ready:
            self.state.setText("Start the IHU first")
            return
        dialog = BreakpointDialog(self, self.program_names())
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.enter(dialog.command())

    def toggle_breakpoint(self):
        """For the instruction that is chosen, or where the IHU is"""
        d = self.debugger
        if not self.ready:
            return
        item = self.code.currentItem()
        if self.view.hasFocus() and not self.physical:
            self.toggle_at(self.view.cursor & ~3)
        elif d.paused and d.context.frames:
            frame = d.context.frames[d.frame]
            address = item.data(Qt.ItemDataRole.UserRole) if item \
                else frame.pc
            d.toggle(address, frame.process)

    def toggle_at(self, address):
        self.debugger.toggle(address, self.process)

    def show_breakpoints(self):
        d = self.debugger
        self.stops.blockSignals(True)
        chosen = self.stops.currentRow()
        self.stops.clear()
        for entry in d.breakpoints if d else ():
            details = []
            if entry["kind"] != "x":
                details.append(KINDS[entry["kind"]].lower())
            if entry["process"]:
                details.append(f"in {entry['process']}")
            if entry.get("condition"):
                details.append(f"if {entry['condition']}")
            if entry.get("go_on"):
                details.append("log only")
            if d.waiting(entry):
                details.append("not loaded")
            item = QListWidgetItem(", ".join(
                [f"{entry['number']}  {entry['label']}", *details]))
            item.setToolTip(item.text())
            item.setCheckState(Qt.CheckState.Checked if entry["on"] else
                               Qt.CheckState.Unchecked)
            self.stops.addItem(item)
        self.stops.setCurrentRow(min(chosen, self.stops.count() - 1))
        self.stops.blockSignals(False)
        self.mark_breakpoints()

    def mark_breakpoints(self):
        """In the code, which is there already"""
        d = self.debugger
        if not d or not d.paused or not d.context.frames:
            return
        frame, colours = d.context.frames[d.frame], style.colours()
        for i in range(self.code.count()):
            item = self.code.item(i)
            address = item.data(Qt.ItemDataRole.UserRole)
            found = d.at(address, frame.process)
            item.setText(("●" if found else " ") + item.text()[1:])
            item.setForeground(QColor(colours[
                "bad" if found else
                "accent" if address == frame.pc else "text"]))

    def chosen_breakpoint(self):
        row = self.stops.currentRow()
        found = self.debugger.breakpoints if self.debugger else []
        return found[row] if 0 <= row < len(found) else None

    def switch_breakpoint(self, item):
        entry = self.debugger.breakpoints[self.stops.row(item)]
        on = item.checkState() == Qt.CheckState.Checked
        if on != entry["on"]:
            # The list is made anew, which must not happen during its signal
            QTimer.singleShot(
                0, self, lambda: self.debugger.switch(entry, on))

    def change_breakpoint(self):
        entry = self.chosen_breakpoint()
        if entry:
            dialog = BreakpointDialog(self, self.program_names(), entry=entry)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                dialog.change(entry)
                self.debugger.save()

    def remove_breakpoint(self):
        entry = self.chosen_breakpoint()
        if entry:
            self.debugger.remove(entry)

    # Watched addresses, which are saved with the machine

    def show_watches(self):
        self.table.setRowCount(len(self.watches))
        for i, watch in enumerate(self.watches):
            place = f"{watch['address']:08X}"
            name = QTableWidgetItem(watch["name"] or place)
            name.setToolTip(f"Address {place} of {watch['process']}"
                            if watch.get("process") else
                            f"{SPACES[watch['physical']]} address {place}")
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
                             else address, self.space)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.watches.append(dialog.result_watch())
            self.save_watches()

    def chosen(self, i=None):
        i = self.table.currentRow() if i is None else i
        return i if 0 <= i < len(self.watches) else None

    def go_to_watch(self, i=None):
        i = self.chosen(i)
        if i is not None:
            watch = self.watches[i]
            self.go(watch["address"], watch["physical"],
                    watch.get("process", ""))

    def remove_watch(self):
        i = self.chosen()
        if i is not None:
            del self.watches[i]
            self.save_watches()

    def save_watches(self):
        self.restart()
        self.show_watches()
        self.session.save_machine()
