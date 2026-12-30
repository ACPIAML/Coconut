"""The main window: machines on the left, the chosen one on the right."""
from copy import deepcopy
from datetime import datetime
from pathlib import Path
import shlex
import time

from PySide6.QtCore import (QByteArray, QPoint, QRect, QSize, QStandardPaths,
                            Qt, QTimer, QUrl)
from PySide6.QtGui import (QActionGroup, QColor, QDesktopServices, QFont,
                           QGuiApplication, QKeySequence, QPainter, QShortcut)
from PySide6.QtWidgets import (QApplication, QDialog, QFileDialog, QFrame,
                               QGridLayout, QHBoxLayout, QInputDialog, QLabel,
                               QLineEdit,
                               QListWidget,
                               QListWidgetItem, QMainWindow, QMenu,
                               QMessageBox, QPushButton, QScrollArea,
                               QSplitter, QStackedWidget, QStyle,
                               QStyledItemDelegate, QToolButton, QVBoxLayout,
                               QWidget)

from . import INSTALLED, images, machines, style, usb
from .agent import AgentError, selection
from .debug import DebugPage
from .car import CarPage
from .debugger import DebuggerWindow
from .dim import DriverDisplay
from .editor import EmulatorSettings, safe_identify
from .log import LogPage
from .package import is_package
from .panel import SidePanel
from .patched import PatchedStart
from .screen import ScreenView
from .session import (FAILED, OFF, PAUSED, RUNNING, STARTING, STATE_NAMES,
                      STOPPING, Session, discard_changes)
from .snapshots import Snapshots
from .subcpu import SubCpuPage
from .welcome import DumpTutorial, Welcome
from .wizard import IhuWizard

STATE_COLOURS = {OFF: "soft", STARTING: "warn", RUNNING: "good",
                 PAUSED: "warn", STOPPING: "warn", FAILED: "bad"}


class MachineDelegate(QStyledItemDelegate):
    """Name, model and state of a machine"""

    def __init__(self, window):
        super().__init__(window)
        self.window = window

    def sizeHint(self, option, _):
        return QSize(120, option.fontMetrics.height() * 2 + 20)

    def paint(self, painter, option, index):
        session = index.data(Qt.ItemDataRole.UserRole)
        c = style.colours()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = option.rect.adjusted(8, 2, -8, -2)
        state = option.state
        chosen = state & QStyle.StateFlag.State_Selected
        if chosen or state & QStyle.StateFlag.State_MouseOver:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(c["chosen" if chosen else "hover"]))
            painter.drawRoundedRect(area, 6, 6)
        painter.setPen(Qt.PenStyle.NoPen)
        if session.machine.colour:
            painter.setBrush(QColor(session.machine.colour))
            painter.drawRoundedRect(area.left(), area.top() + 7, 4,
                                    area.height() - 14, 2, 2)
        painter.setBrush(QColor(c[STATE_COLOURS[session.state]]))
        if session.state == OFF:
            painter.setPen(QColor(c["soft"]))
            painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(area.left() + 12, area.center().y() - 3, 8, 8)
        text = area.adjusted(32, 6, -10, -6)
        half = text.height() // 2
        font = QFont(option.font)
        font.setWeight(QFont.Weight.DemiBold)
        for row, value, colour, use in (
                (0, session.machine.name, "text", font),
                (1, self.window.model_name(session.machine)
                 if session.state == OFF else STATE_NAMES[session.state],
                 "soft", option.font)):
            painter.setFont(use)
            painter.setPen(QColor(c[colour]))
            line = QRect(text.left(), text.top() + row * half, text.width(),
                         half)
            painter.drawText(
                line, Qt.AlignmentFlag.AlignVCenter,
                painter.fontMetrics().elidedText(
                    value, Qt.TextElideMode.ElideRight, line.width()))
        painter.restore()

    # Renaming in the list

    def createEditor(self, parent, option, index):
        editor = QLineEdit(parent, maxLength=80)
        editor.setAccessibleName("Name")
        return editor

    def updateEditorGeometry(self, editor, option, index):
        height = editor.sizeHint().height()
        area = option.rect.adjusted(30, 0, -12, 0)
        editor.setGeometry(area.left(), area.center().y() - height // 2,
                           area.width(), height)

    def setEditorData(self, editor, index):
        editor.setText(
            index.data(Qt.ItemDataRole.UserRole).machine.name)
        editor.selectAll()

    def setModelData(self, editor, model, index):
        session, name = index.data(Qt.ItemDataRole.UserRole), editor.text()
        # Sorting the list again would remove the editor that is in use
        QTimer.singleShot(0, lambda: self.window.set_name(session, name))


class Overview(QScrollArea):
    """What a machine is made of, shown while it is off"""

    def __init__(self, window):
        super().__init__(widgetResizable=True)
        self.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMinimumWidth(320)
        self.window = window

    def show_session(self, session):
        page = QWidget(objectName="page")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)
        machine = session.machine
        board = self.window.library.boards.get(machine.board)
        if session.state == FAILED:
            layout.addWidget(self.error(session.error))
        card = QFrame(objectName="card")
        card.setMaximumWidth(760)
        grid = QGridLayout(card)
        grid.setContentsMargins(18, 14, 18, 16)
        grid.setHorizontalSpacing(20)
        grid.setVerticalSpacing(4)
        grid.setColumnMinimumWidth(0, 85)
        grid.setColumnStretch(1, 1)
        if not board:
            grid.addWidget(QLabel(f"The model “{machine.board}” is not "
                                  "installed.", objectName="bad"), 0, 0)
        else:
            self.entry(grid, "Model", board["name"], board["description"])
            if machine.note:
                self.entry(grid, "Note", machine.note, "")
            for slot in board["storage"]:
                self.storage(grid, slot, machine)
            graphics = dict(machines.GRAPHICS).get(machine.graphics, "")
            chosen = [f"Graphics: {graphics.lower()}",
                      "sound on" if machine.sound else "sound off"]
            for option in board["options"]:
                value = machine.options.get(option["id"],
                                            option.get("default"))
                chosen += [f"{option['name'].lower()}: {e['name']}"
                           for e in option["choices"] if e["id"] == value]
            if machine.android_auto and machine.agent and \
                    board.get("android_auto"):
                chosen.append("Android Auto on")
            if machine.debug_port:
                chosen.append(f"debugger on port {machine.debug_port}" + (
                    ", waits at power-on" if machine.debug_wait else ""))
            if machine.debug_board and board.get("debug_board"):
                chosen.append("debug board connected")
            self.entry(grid, "Emulation", ", ".join(chosen), "")
        layout.addWidget(card)
        row = QHBoxLayout()
        change = QPushButton("Change setup…")
        change.clicked.connect(self.window.edit)
        row.addWidget(change)
        row.addWidget(QLabel(
            "Read-only: changes are lost when you switch it off."
            if machine.read_only else
            "Changes are saved separately from your dumps.",
            objectName="soft", wordWrap=True), 1)
        layout.addLayout(row)
        layout.addStretch()
        self.setWidget(page)

    @staticmethod
    def error(text):
        box = QFrame(objectName="error")
        box.setMaximumWidth(760)
        layout = QVBoxLayout(box)
        layout.setContentsMargins(18, 12, 18, 12)
        layout.addWidget(QLabel("Stopped unexpectedly", objectName="bad"))
        message = QLabel(text, wordWrap=True)
        message.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        message.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(message)
        return box

    @staticmethod
    def entry(grid, name, value, detail, detail_style="soft", tip=""):
        row = grid.rowCount()
        grid.setRowMinimumHeight(row, 28)
        grid.addWidget(QLabel(name, objectName="soft"), row, 0,
                       Qt.AlignmentFlag.AlignBottom)
        label = QLabel(value, toolTip=tip, wordWrap=True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        grid.addWidget(label, row, 1, Qt.AlignmentFlag.AlignBottom)
        if detail:
            grid.addWidget(QLabel(detail, objectName=detail_style,
                                  wordWrap=True), row + 1, 1)

    def storage(self, grid, slot, machine):
        path = machine.file(slot["id"])
        if not path:
            self.entry(grid, slot["name"], "None", slot.get("missing", ""),
                       "warn" if slot.get("required") else "soft")
            return
        info, problem = safe_identify(path)
        if info:
            problem = info.problem
        elif not problem:
            problem = "Not a dump"
        detail = problem or f"{images.size_text(info.size)}. {info.detail}"
        if not problem and machine.file(slot.get("pair_with", "")):
            detail += ". Adjusted to the eMMC when it starts"
        parts = machine.storage[slot["id"]].get("partitions", {})
        if parts:
            detail += "\n" + "\n".join(
                f"Partition {n} from {Path(p).name}"
                for n, p in sorted(parts.items()))
        self.entry(grid, slot["name"], Path(path).name, detail,
                   "warn" if problem else "soft", path)


class Window(QMainWindow):
    def __init__(self, library):
        super().__init__()
        self.library = library
        self.sessions = {}
        self.views = {}
        self.session = None
        self.closing = False
        self.setWindowTitle("Coconut")
        self.setMinimumSize(820, 560)
        self.setAcceptDrops(True)
        self.resize(1180, 860)
        self.build()
        self.restyle()
        QGuiApplication.styleHints().colorSchemeChanged.connect(
            self.change_scheme)
        self.fill_list()
        saved = library.settings
        if "geometry" in saved:
            self.restoreGeometry(QByteArray.fromBase64(
                saved["geometry"].encode()))
        self.panel.open(saved.get("panel_page"))
        self.panel_button.setChecked(saved.get("panel", True))
        if "debugger" in saved:
            self.debugger.set_place(saved["debugger"])
        if "driver_display" in saved:
            self.driver_display.restore(saved["driver_display"])
        self.clock = QTimer(self, interval=1000)
        self.clock.timeout.connect(self.tick)
        self.clock.start()

    # Construction

    def build(self):
        centre = QWidget()
        outer = QHBoxLayout(centre)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.setCentralWidget(centre)

        side = QWidget(objectName="side")
        side.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        side.setFixedWidth(230)
        column = QVBoxLayout(side)
        column.setContentsMargins(0, 12, 0, 10)
        top = QHBoxLayout()
        top.setContentsMargins(16, 0, 10, 4)
        self.brand_icon = QLabel()
        top.addWidget(self.brand_icon)
        top.addWidget(QLabel("Coconut", objectName="brand"), 1)
        self.add_button = QToolButton(toolTip="Add an IHU (Ctrl+N)")
        self.add_button.setAccessibleName("Add an IHU")
        self.add_button.clicked.connect(lambda: self.add())
        top.addWidget(self.add_button)
        column.addLayout(top)
        self.list = QListWidget()
        self.list.setAccessibleName("IHUs")
        self.list.setMouseTracking(True)
        self.list.setItemDelegate(MachineDelegate(self))
        self.list.currentItemChanged.connect(self.choose)
        self.list.setEditTriggers(QListWidget.EditTrigger.NoEditTriggers)
        self.list.itemDoubleClicked.connect(lambda _: self.start())
        self.list.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self.list_menu)
        column.addWidget(self.list, 1)
        settings = QPushButton("Emulator settings…", objectName="flat")
        settings.setVisible(not INSTALLED)      # Its QEMU is part of it
        settings.clicked.connect(self.change_settings)
        row = QHBoxLayout()
        row.setContentsMargins(8, 0, 8, 0)
        row.addWidget(settings)
        column.addLayout(row)
        # With setMenu(), the text would not line up with the button above
        appearance = QPushButton("Appearance…", objectName="flat")
        self.appearance_menu = menu = QMenu(appearance)
        group = QActionGroup(menu)
        self.appearances = {}
        for name, title in style.NAMES.items():
            action = menu.addAction(title)
            action.setCheckable(True)
            action.setChecked(name == style.chosen)
            action.triggered.connect(
                lambda _, n=name: self.change_appearance(n))
            group.addAction(action)
            self.appearances[name] = action
        appearance.clicked.connect(lambda: menu.popup(
            appearance.mapToGlobal(QPoint(0, -menu.sizeHint().height()))))
        row = QHBoxLayout()
        row.setContentsMargins(8, 0, 8, 0)
        row.addWidget(appearance)
        column.addLayout(row)
        outer.addWidget(side)

        self.pages = QStackedWidget()
        outer.addWidget(self.pages, 1)
        self.empty = QWidget()
        column = QVBoxLayout(self.empty)
        column.addStretch()
        column.addWidget(QLabel("No IHU yet", objectName="title"), 0,
                         Qt.AlignmentFlag.AlignCenter)
        column.addWidget(QLabel("You need dumps of its storage.",
                                objectName="soft"), 0,
                         Qt.AlignmentFlag.AlignCenter)
        first = QPushButton("Add an IHU…", objectName="primary")
        first.clicked.connect(lambda: self.add())
        column.addWidget(first, 0, Qt.AlignmentFlag.AlignCenter)
        guide = QPushButton("How to dump your car…", objectName="flat")
        guide.clicked.connect(self.explain_dumps)
        column.addWidget(guide, 0, Qt.AlignmentFlag.AlignCenter)
        column.addStretch()
        self.pages.addWidget(self.empty)

        main = QWidget()
        column = QVBoxLayout(main)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(self.build_head())
        self.split = QSplitter(Qt.Orientation.Horizontal,
                               childrenCollapsible=False, handleWidth=10)
        self.split.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget()
        self.overview = Overview(self)
        self.stack.addWidget(self.overview)
        self.split.addWidget(self.stack)
        # Further pages go here, see SidePanel for what they need
        self.log_page = LogPage()
        self.log_page.place_chosen.connect(self.show_place)
        self.panel = SidePanel(self.log_page, CarPage(), SubCpuPage(),
                               DebugPage())
        self.debugger = DebuggerWindow()
        self.debugger.shown.connect(self.debugger_button.setChecked)
        self.driver_display = DriverDisplay(self)
        self.panel.closed.connect(
            lambda: self.panel_button.setChecked(False))
        holder = QWidget()
        inner = QHBoxLayout(holder)
        inner.setContentsMargins(0, 12, 12, 12)
        inner.addWidget(self.panel)
        self.panel_holder = holder
        self.split.addWidget(holder)
        self.split.setStretchFactor(0, 1)
        self.split.setSizes([560, 360])
        column.addWidget(self.split, 1)
        self.pages.addWidget(main)

        self.toast = QLabel(self, objectName="toast", visible=False)
        self.toast.setWordWrap(True)
        self.toast_timer = QTimer(self, interval=5000, singleShot=True)
        self.toast_timer.timeout.connect(self.toast.hide)

        for keys, action in (("Ctrl+N", self.add), ("Ctrl+E", self.edit),
                             ("F2", self.rename),
                             ("F5", self.start), ("F6", self.pause),
                             ("F7", self.snapshots),
                             ("Ctrl+S", self.screenshot),
                             ("Ctrl+R", self.run_again),
                             ("Ctrl+L", lambda: self.toggle_page("log")),
                             ("Ctrl+K", lambda: self.toggle_page("car")),
                             ("Ctrl+U", lambda: self.toggle_page("subcpu")),
                             ("Ctrl+M", self.debugger_button.click),
                             ("Ctrl+I", self.show_driver_display),
                             ("Ctrl+D", lambda: self.toggle_page("debug"))):
            QShortcut(QKeySequence(keys), self, activated=action)

    def build_head(self):
        head = QWidget(objectName="head")
        head.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        row = QHBoxLayout(head)
        row.setContentsMargins(24, 10, 14, 10)
        row.setSpacing(4)
        names = QVBoxLayout()
        names.setSpacing(0)
        self.title = QLabel(objectName="title")
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setMinimumWidth(60)
        self.state = QLabel(objectName="soft")
        names.addWidget(self.title)
        names.addWidget(self.state)
        row.addLayout(names, 1)
        self.power = QPushButton(objectName="primary")
        self.power.clicked.connect(self.toggle_power)
        row.addWidget(self.power)
        row.addSpacing(8)

        def tool(name, icon, tip, action=None):
            button = QToolButton(toolTip=tip)
            button.setIconSize(QSize(20, 20))
            button.setAccessibleName(name)
            button.setProperty("icon_name", icon)
            if action:
                button.clicked.connect(action)
            row.addWidget(button)
            return button

        self.pause_button = tool("Pause", "pause", "Pause (F6)", self.pause)
        self.restart_button = tool("Restart", "restart", "Restart the IHU",
                                   self.restart)
        self.app_button = tool("Programs", "app",
                               "Run programs and install apps (Ctrl+R: repeat)")
        self.app_button.setPopupMode(
            QToolButton.ToolButtonPopupMode.InstantPopup)
        self.app_menu = QMenu(self)
        self.app_menu.aboutToShow.connect(self.fill_app_menu)
        self.app_button.setMenu(self.app_menu)
        self.usb_button = tool("USB", "usb", "USB devices")
        self.usb_button.setPopupMode(
            QToolButton.ToolButtonPopupMode.InstantPopup)
        self.usb_menu = QMenu(self)
        self.usb_menu.aboutToShow.connect(self.fill_usb_menu)
        self.usb_button.setMenu(self.usb_menu)
        self.snapshot_button = tool("Snapshots", "snapshot",
                                    "Snapshots (F7)", self.snapshots)
        self.shot_button = tool("Screenshot", "camera",
                                "Save a screenshot (Ctrl+S)", self.screenshot)
        self.debugger_button = tool("Debugger", "console",
                                    "Debugger (Ctrl+M)", self.show_debugger)
        self.debugger_button.setCheckable(True)
        self.panel_button = tool("Side panel", "panel", "Side panel")
        self.panel_button.setCheckable(True)
        self.panel_button.toggled.connect(self.show_panel)
        self.more_button = tool("More", "more", "More")
        self.more_button.setPopupMode(
            QToolButton.ToolButtonPopupMode.InstantPopup)
        self.more_menu = QMenu(self)
        self.more_menu.aboutToShow.connect(
            lambda: self.fill_menu(self.more_menu))
        self.more_button.setMenu(self.more_menu)
        self.tools = [self.pause_button, self.restart_button, self.app_button,
                      self.usb_button, self.snapshot_button, self.shot_button,
                      self.debugger_button, self.panel_button,
                      self.more_button]
        return head

    def change_scheme(self):
        style.apply(QApplication.instance(), self.library.folder)
        self.restyle()

    def change_appearance(self, name):
        style.choose(name)
        self.appearances[style.chosen].setChecked(True)
        self.change_scheme()
        self.library.settings["appearance"] = name
        self.attempt(self.library.save_settings)

    def restyle(self):
        self.setWindowIcon(style.icon("coconut"))
        self.brand_icon.setPixmap(style.icon("coconut").pixmap(22, 22))
        self.add_button.setIcon(style.icon("add"))
        for button in self.tools:
            button.setIcon(style.icon(button.property("icon_name")))
        self.panel.restyle()
        self.debugger.restyle()
        if self.session:
            self.refresh()

    # The list of machines

    def model_name(self, machine):
        board = self.library.boards.get(machine.board)
        return board["name"] if board else "Unknown model"

    def session_of(self, machine):
        if machine.id not in self.sessions:
            session = Session(self.library, machine, self)
            session.changed.connect(lambda: self.on_changed(session))
            session.note.connect(self.say)
            session.debugger.hit.connect(
                lambda: self.stopped_at_breakpoint(session))
            self.sessions[machine.id] = session
        return self.sessions[machine.id]

    def fill_list(self, chosen=None):
        chosen = chosen or self.library.settings.get("last")
        self.list.blockSignals(True)
        self.list.clear()
        current = 0
        for i, machine in enumerate(self.library.machines):
            item = QListWidgetItem(machine.name)
            item.setData(Qt.ItemDataRole.UserRole, self.session_of(machine))
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
            self.list.addItem(item)
            if machine.id == chosen:
                current = i
        self.list.blockSignals(False)
        if self.library.machines:
            self.list.setCurrentRow(current)
            self.choose(self.list.currentItem())
        else:
            self.session = None
            self.panel.show_session(None)
            self.debugger.show_session(None)
            self.driver_display.show_session(None)
        self.pages.setCurrentIndex(1 if self.library.machines else 0)
        self.list.setFocus()

    def choose(self, item, _=None):
        if item:
            self.session = item.data(Qt.ItemDataRole.UserRole)
            self.panel.show_session(self.session)
            self.debugger.show_session(self.session)
            self.driver_display.show_session(self.session)
            self.refresh()

    def list_menu(self, position):
        item = self.list.itemAt(position)
        if item:
            self.list.setCurrentItem(item)
            menu = QMenu(self)
            self.fill_menu(menu)
            menu.exec(self.list.viewport().mapToGlobal(position))

    # State

    def on_changed(self, session):
        self.list.viewport().update()
        if session is self.session:
            self.refresh()
        if self.closing and not any(s.active for s in self.sessions.values()):
            self.close()

    def refresh(self):
        s = self.session
        state = s.state
        self.title.setText(s.machine.name)
        self.tick()
        self.power.setText("Cut the power" if s.shutting_down else
                           "Switch off" if s.active else "Start")
        self.power.setIcon(style.icon("power" if s.active else "start",
                                      "on_accent"))
        self.power.setEnabled(not s.task and
                              (state != STOPPING or s.shutting_down))
        self.power.setToolTip("Unsaved data is lost"
                              if s.shutting_down else "")
        works = state in (RUNNING, PAUSED) and not s.task
        self.snapshot_button.setEnabled(works or not s.active)
        for button in (self.pause_button, self.restart_button,
                       self.shot_button):
            button.setEnabled(works)
        board = self.library.boards.get(s.machine.board) or {}
        self.app_button.setVisible(bool(board.get("agent")) and
                                   s.machine.agent)
        self.app_button.setEnabled(s.agent.ready and state == RUNNING and
                                   not s.task)
        self.usb_button.setVisible(bool(board.get("usb")))
        self.usb_button.setEnabled(works)
        paused = state == PAUSED
        self.pause_button.setIcon(style.icon("start" if paused else "pause"))
        self.pause_button.setToolTip("Continue (F6)" if paused
                                     else "Pause (F6)")
        self.pause_button.setAccessibleName("Continue" if paused else "Pause")
        if s.active:
            self.stack.setCurrentWidget(self.screen_page(s))
        else:
            self.drop_screens(s)
            self.overview.show_session(s)
            self.stack.setCurrentWidget(self.overview)
        self.show_panel(self.panel_button.isChecked())

    def screen_page(self, session):
        """The screens of a machine next to each other"""
        name = session.machine.id
        if name not in self.views:
            page = QWidget()
            row = QHBoxLayout(page)
            row.setContentsMargins(12, 12, 2, 12)
            for i, screen in enumerate(session.board["screens"]):
                if not screen.get("messages"):     # Has its own window
                    row.addWidget(ScreenView(session, i), 1)
            self.views[name] = page
            self.stack.addWidget(page)
        return self.views[name]

    def drop_screens(self, session):
        page = self.views.pop(session.machine.id, None)
        if page:
            self.stack.removeWidget(page)
            page.deleteLater()

    def tick(self):
        s = self.session
        if not s:
            return
        text = "Saving data, about 25 seconds" if s.shutting_down \
            else STATE_NAMES[s.state]
        if s.state in (STARTING, RUNNING):
            seconds = int(time.monotonic() - s.started_at)
            text += f" for {seconds // 60}:{seconds % 60:02}"
        if s.task:
            text = s.task
        elif s.agent.busy:
            text += f", {s.agent.busy[0].lower()}{s.agent.busy[1:]}"
        elif s.agent.programs:
            names = dict.fromkeys(p.name for p in s.agent.programs.values())
            text += f", running {', '.join(names)}"
        if s.patched:
            text += ", patched"
            files = sum(p["on"] for p in s.machine.patches)
            if files:
                text += f": {files} file{'s' if files > 1 else ''}"
            if s.machine.kernel:
                text += " and own NK" if files else ": own NK"
        if s.usb:
            text += f", USB: {', '.join(s.usb.values())}"
        if s.capture and s.active:
            text += ", recording internet"
        self.state.setText(text)

    def toggle_page(self, name):
        """Open a page of the side panel, or hide the panel if it is open"""
        if not self.panel_button.isEnabled():
            return
        shown = self.panel_button.isChecked() and self.panel.current == name
        self.panel.open(name)
        self.panel_button.setChecked(not shown)

    def show_panel(self, wanted):
        # The log of the last run stays readable when it has ended
        present = bool(self.session) and (self.session.active or
                                          bool(self.session.log))
        self.panel_button.setEnabled(present)
        self.panel_holder.setVisible(wanted and present)
        self.debugger_button.setEnabled(present)

    def show_debugger(self, wanted=True):
        if wanted and self.debugger_button.isEnabled():
            self.debugger.show()
            self.debugger.setWindowState(
                self.debugger.windowState() & ~Qt.WindowState.WindowMinimized)
            self.debugger.raise_()
            self.debugger.activateWindow()
        else:
            self.debugger.close()

    def show_driver_display(self):
        """Or close it"""
        window = self.driver_display
        if window.isVisible():
            window.close()
        elif self.session and self.session.active and \
                window.number(self.session) is not None:
            window.show()

    def show_place(self, address, program):
        """Something in the log was chosen"""
        self.show_debugger()
        self.debugger.go(address, False, program)

    def stopped_at_breakpoint(self, session):
        """Without the window, it would only seem to hang"""
        if session is self.session and not self.debugger.isVisible():
            self.show_debugger()

    def say(self, text):
        self.toast.setText(text)
        place = self.stack.geometry().translated(
            self.stack.parentWidget().mapTo(self, QPoint(0, 0)))
        width = min(420, place.width() - 40)
        self.toast.setFixedWidth(width)
        self.toast.adjustSize()
        self.toast.move(place.center().x() - width // 2,
                        place.bottom() - self.toast.height() - 24)
        self.toast.show()
        self.toast.raise_()
        self.toast_timer.start()

    # Actions

    def start(self):
        if self.session and not self.session.active:
            self.session.start()

    def start_patched(self):
        s = self.session
        if not s or s.active or not machines.can_patch(self.library,
                                                       s.machine):
            return
        machine = deepcopy(s.machine)
        wanted = PatchedStart(self.library, machine, self).exec()
        if machine != s.machine:
            if not self.attempt(self.library.save, machine):
                return
            s.machine = machine
            self.fill_list(machine.id)
        if wanted == QDialog.DialogCode.Accepted:
            s.start(patched=True)

    def toggle_power(self):
        if self.session.active:
            self.session.stop()
        else:
            self.start()

    def pause(self):
        """Also goes on"""
        if self.session and self.session.state in (RUNNING, PAUSED):
            self.session.toggle_pause()

    def restart(self):
        self.session.reset()

    def snapshots(self):
        s = self.session
        if not s or not self.snapshot_button.isEnabled():
            return
        QGuiApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            dialog = Snapshots(s, self)
        finally:
            QGuiApplication.restoreOverrideCursor()
        dialog.exec()

    def screenshot(self):
        page = self.session and self.views.get(self.session.machine.id)
        shots = [i for v in page.findChildren(ScreenView)
                 if not (i := v.image()).isNull()] if page else []
        extra = self.driver_display.picture.image
        if self.driver_display.isVisible() and not extra.isNull():
            shots.append(extra)
        if not shots:
            return
        folder = Path(QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.PicturesLocation)) / "Coconut"
        folder.mkdir(parents=True, exist_ok=True)
        now = datetime.now().strftime("%Y-%m-%d %H.%M.%S")
        for i, shot in enumerate(shots):
            end = f" screen {i + 1}" if len(shots) > 1 else ""
            path = folder / f"{self.session.machine.id} {now}{end}.png"
            self.say(f"Saved in {folder.parent.name}/Coconut as {path.name}"
                     if shot.save(str(path)) else "Could not save it there")

    # Programs. The arguments and the last choices are kept for all IHUs

    def fill_app_menu(self):
        menu, agent = self.app_menu, self.session.agent
        menu.clear()
        menu.addAction("Run a program…", self.choose_program)
        menu.addAction("Run a program from a folder…", self.choose_folder)
        menu.addAction("Install an app package (ZIP)…", self.choose_package)
        menu.addAction("Install an app package from a folder…",
                       self.choose_package_folder)
        menu.addSeparator()
        for entry in self.library.settings.get("programs", []):
            if "package" in entry:
                name = Path(entry["package"]).name.replace("&", "&&")
                menu.addAction(f"Install {name}", lambda e=entry:
                               self.install(e["package"]))
                continue
            name = Path(entry["program"]).name.replace("&", "&&")
            if entry["arguments"]:
                name += " " + entry["arguments"].replace("&", "&&")
            menu.addAction(f"Run {name}",
                           lambda e=entry: self.launch(e["paths"],
                                                       e["arguments"]))
        menu.addAction("Run with arguments…", self.ask_arguments).setEnabled(
            any("program" in e
                for e in self.library.settings.get("programs", [])))
        if agent.programs:
            menu.addSeparator()
        for pid, program in agent.programs.items():
            menu.addAction("Stop " + program.name.replace("&", "&&"),
                           lambda p=pid: agent.stop(p))

    def choose_program(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "A program, with the DLLs and files it needs", "",
            "Programs and their files (*)")
        if paths:
            self.launch(paths)

    def choose_folder(self):
        path = QFileDialog.getExistingDirectory(
            self, "Folder with one program and its files")
        if path:
            self.launch([path])

    def choose_package(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "App package for QtArbiter", "", "Packages (*.zip)")
        if path:
            self.install(path)

    def choose_package_folder(self):
        path = QFileDialog.getExistingDirectory(
            self, "Folder with ManifestFile.ini and the app's files")
        if path:
            self.install(path)

    def install(self, path):
        path = str(Path(path))
        if self.session.agent.install(path):
            self.remember({"package": path})

    def remember(self, entry):
        """Put a choice at the top of the menu"""
        def same(other):
            return all(other.get(k) == entry.get(k)
                       for k in ("package", "program", "arguments"))
        self.library.settings["programs"] = [entry, *(
            e for e in self.library.settings.get("programs", [])
            if not same(e))][:8]
        self.attempt(self.library.save_settings)

    def ask_arguments(self):
        last = next(e for e in self.library.settings["programs"]
                    if "program" in e)
        text, ok = QInputDialog.getText(
            self, "Coconut", f"Arguments for {Path(last['program']).name}:",
            text=last["arguments"])
        if ok:
            self.launch(last["paths"], text.strip())

    def run_again(self):
        """Fetches the files again, so it runs what was built last"""
        recent = self.library.settings.get("programs")
        if self.session and self.session.active and recent and \
                not self.session.task:
            if "package" in recent[0]:
                self.install(recent[0]["package"])
            else:
                self.launch(recent[0]["paths"], recent[0]["arguments"])

    def launch(self, paths, arguments=""):
        paths = [str(Path(p)) for p in paths]
        try:
            program, files = selection(paths)
        except (AgentError, OSError) as error:
            self.say(str(error))
            return
        if not self.session.agent.run(files, program, arguments):
            return
        self.remember({"program": str(program), "paths": paths,
                       "arguments": arguments})

    def dropped(self, event):
        s = self.session
        if s and s.active and s.agent.ready and not s.task and event.mimeData().hasUrls():
            return [u.toLocalFile() for u in event.mimeData().urls()
                    if u.isLocalFile()]
        return []

    def dragEnterEvent(self, event):
        if self.dropped(event):
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = self.dropped(event)
        packages = [p for p in paths if is_package(p)]
        event.acceptProposedAction()
        if packages and len(paths) > 1:
            self.say("Drop packages one at a time")
        elif packages:
            self.install(packages[0])
        elif paths:
            self.launch(paths)

    def fill_usb_menu(self):
        menu, session = self.usb_menu, self.session
        menu.clear()
        # The car has one USB port, and a stick cannot be switched while it is
        # plugged in
        free = not (session.usb or session.usb_busy)
        menu.addAction("Plug in a disk image…", self.plug_usb).setEnabled(free)
        devices = menu.addMenu("Plug in a USB device")
        devices.setEnabled(free)
        devices.aboutToShow.connect(lambda: self.fill_usb_devices(devices))
        for stick, name in session.usb.items():
            menu.addAction(f"Unplug {name}",
                           lambda s=stick: session.eject_usb(s))
        menu.addSeparator()
        switch = menu.addAction("Read-only")
        switch.setCheckable(True)
        switch.setChecked(bool(self.library.settings.get("usb_read_only")))
        switch.setEnabled(free)
        switch.toggled.connect(self.set_usb_read_only)

    def fill_usb_devices(self, menu):
        session = self.session

        def show(devices):
            try:
                menu.clear()
            except RuntimeError:
                return              # closed in the meantime
            for device in devices:
                menu.addAction(device.title.replace("&", "&&"),
                               lambda d=device: self.plug_device(session, d))
            if not devices:
                menu.addAction("No devices found").setEnabled(False)

        menu.clear()
        menu.addAction("Looking…").setEnabled(False)
        session.list_usb(show)

    def plug_device(self, session, device):
        box = QMessageBox(self)
        box.setWindowTitle("USB device")
        box.setText(device.title)
        box.setStandardButtons(QMessageBox.StandardButton.Cancel)
        if device.needs_usbdk:
            box.setInformativeText(
                "Windows only hands over this device if UsbDk is installed. "
                "After installing it, start the IHU again.")
            action = box.addButton("Get UsbDk",
                                   QMessageBox.ButtonRole.AcceptRole)
        else:
            box.setInformativeText(
                "This computer cannot use it until you unplug it from the IHU." +
                (" The IHU can change the files on it." if device.is_disk
                 else ""))
            action = box.addButton("Plug in",
                                   QMessageBox.ButtonRole.AcceptRole)
        box.setDefaultButton(action)
        box.exec()
        if box.clickedButton() is not action:
            return
        if device.needs_usbdk:
            QDesktopServices.openUrl(QUrl(usb.USBDK_PAGE))
        else:
            session.insert_usb_device(device)

    def set_usb_read_only(self, wanted):
        self.library.settings["usb_read_only"] = wanted
        self.attempt(self.library.save_settings)

    def plug_usb(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Image of a USB stick", "",
            "Disk images (*.img *.raw *.bin *.qcow2);;All files (*)")
        if path:
            self.session.insert_usb(
                str(Path(path)),
                bool(self.library.settings.get("usb_read_only")))

    def fill_menu(self, menu):
        s = self.session
        menu.clear()
        menu.addAction("Start with patched files…", self.start_patched
                       ).setEnabled(not s.active and machines.can_patch(
                           self.library, s.machine))
        menu.addSeparator()
        menu.addAction("Change setup…", self.edit).setEnabled(not s.active)
        menu.addAction("Rename\tF2", self.rename)
        menu.addAction("Duplicate", self.duplicate)
        menu.addAction("Discard saved changes…", self.discard
                       ).setEnabled(not s.active)
        menu.addAction("Remove…", self.remove).setEnabled(not s.active)
        menu.addSeparator()
        if self.driver_display.number(s) is not None:
            action = menu.addAction("Driver display\tCtrl+I",
                                    self.show_driver_display)
            action.setCheckable(True)
            action.setChecked(self.driver_display.isVisible())
            action.setEnabled(s.active or self.driver_display.isVisible())
        if s.capture:
            menu.addAction("Stop recording internet traffic",
                           lambda: s.record(""))
        elif s.internet is not None:
            menu.addAction("Record internet traffic…", self.record_traffic)
        menu.addAction("Open hardware log", self.open_hardware_log
                       ).setEnabled(bool(s.hardware_log))
        menu.addAction("Copy QEMU command", self.copy_command
                       ).setEnabled(bool(s.command))

    def record_traffic(self):
        s = self.session
        if not s.internet:
            QMessageBox.information(
                self, "Coconut", "This IHU has no internet. Switch it off, "
                "then turn on Internet in Change setup > Options.")
            return
        name = f"{s.machine.id} {datetime.now():%Y-%m-%d %H-%M}.pcap"
        folder = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DocumentsLocation)
        path, _ = QFileDialog.getSaveFileName(
            self, "Record internet traffic", str(Path(folder, name)),
            "Captures for Wireshark (*.pcap)")
        if path:
            s.record(str(Path(path)))
            if not s.active:
                self.say("Records from the next start on")

    def open_hardware_log(self):
        if not QDesktopServices.openUrl(
                QUrl.fromLocalFile(self.session.hardware_log)):
            self.say(f"Could not open {self.session.hardware_log}")

    def copy_command(self):
        QGuiApplication.clipboard().setText(shlex.join(self.session.command))
        self.say("Copied")

    def attempt(self, action, *arguments):
        """Changes to saved files can fail"""
        try:
            action(*arguments)
            return True
        except OSError as error:
            QMessageBox.warning(self, "Coconut", f"Not saved: {error}")
            return False

    def welcome(self):
        """Before the window is shown for the first time"""
        settings = self.library.settings
        if settings.get("welcomed") or self.library.machines:
            return
        dialog = Welcome(self.library, self.change_appearance)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        settings["welcomed"] = True
        self.attempt(self.library.save_settings)
        if accepted:
            QTimer.singleShot(0, self, lambda: self.add(dialog.folder))

    def explain_dumps(self):
        dialog = DumpTutorial(self.library, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.add(dialog.folder)

    def add(self, folder=""):
        """folder: where to look for dumps first"""
        if not self.library.boards:
            return
        board = next(iter(self.library.boards.values()))
        machine = machines.Machine(
            "", self.library.new_name(board["name"]), board["id"])
        dialog = IhuWizard(self.library, machine, self, new=True,
                           folder=folder)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            machine.id = self.library.new_id(machine.name)
            if self.attempt(self.library.save, machine):
                self.fill_list(machine.id)
                if dialog.start_now:
                    self.start()

    def rename(self):
        if self.session:
            self.list.editItem(self.list.currentItem())

    def set_name(self, session, name):
        """Also while it runs"""
        name = name.strip()
        if not name or name == session.machine.name:
            return
        renamed = deepcopy(session.machine)
        renamed.name = name
        if self.attempt(self.library.save, renamed):
            session.machine = renamed
            self.fill_list(renamed.id)

    def edit(self):
        if not self.session or self.session.active:
            return
        old = self.session.machine
        machine = deepcopy(old)
        dialog = IhuWizard(self.library, machine, self)
        if dialog.exec() == QDialog.DialogCode.Accepted and \
                self.attempt(self.library.save, machine):
            self.session.machine = machine
            self.fill_list(machine.id)

    def duplicate(self):
        machine = deepcopy(self.session.machine)
        machine.name = self.library.new_name(f"{machine.name} (copy)")
        machine.id = self.library.new_id(machine.name)
        if self.attempt(self.library.save, machine):
            self.fill_list(machine.id)

    def forget(self, machine):
        QGuiApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            discard_changes(self.library, machine)
            return True
        except OSError as error:
            self.say(f"Could not delete the saved changes: {error}")
            return False
        finally:
            QGuiApplication.restoreOverrideCursor()

    def discard(self):
        machine = self.session.machine
        answer = QMessageBox.question(
            self, "Discard", f"Delete everything “{machine.name}” has saved, "
                             "including snapshots?\n\nThis cannot be undone.")
        if answer == QMessageBox.StandardButton.Yes and self.forget(machine):
            self.say("Saved changes deleted")

    def remove(self):
        machine = self.session.machine
        answer = QMessageBox.question(
            self, "Remove", f"Remove “{machine.name}”?\n\nIts saved changes "
                            "and snapshots are deleted. Your dumps are kept.")
        if answer == QMessageBox.StandardButton.Yes and \
                self.attempt(self.library.remove, machine):
            self.forget(machine)
            self.drop_screens(self.session)
            self.panel.show_session(None)
            self.debugger.show_session(None)
            self.driver_display.show_session(None)
            self.debugger.console.forget(self.session)
            self.sessions.pop(machine.id).deleteLater()
            self.fill_list()

    def change_settings(self):
        dialog = EmulatorSettings(self.library.settings, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.library.settings.update(dialog.result_settings())
            self.attempt(self.library.save_settings)

    def closeEvent(self, event):
        active = [s for s in self.sessions.values() if s.active]
        if active and not self.closing:
            names = ", ".join(s.machine.name for s in active)
            answer = QMessageBox.question(
                self, "Coconut", f"Switch off {names} and close?")
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        if active:
            self.closing = True
            for session in active:
                session.stop()
            event.ignore()      # on_changed() closes when they have ended
            return
        settings = self.library.settings
        settings["geometry"] = bytes(self.saveGeometry().toBase64()).decode()
        settings["panel"] = self.panel_button.isChecked()
        settings["panel_page"] = self.panel.current
        settings["debugger"] = self.debugger.place()
        settings["driver_display"] = self.driver_display.place()
        self.debugger.close()
        self.driver_display.close()
        if self.session:
            settings["last"] = self.session.machine.id
        try:
            self.library.save_settings()
        except OSError:
            pass                # Only the window's place is lost
        event.accept()
