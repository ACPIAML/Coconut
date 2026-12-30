"""The driver display in a small window: the map, and the texts below it."""
import base64
import struct

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QGridLayout, QLabel, QWidget

from . import session as sessions
from .screen import ScreenView

# Of the messages from the IHU: the property that has it, and where items start
MESSAGES = {"Media": ("sound", 2), "Navigation": ("navigation", 3)}
TEXT = 1


def texts(data, start):
    """The texts in a message. It can be cut off, as pictures make it long"""
    found, position = [], start
    while position + 9 <= len(data):
        # Number, kind, two for the layout, chosen, length
        _, kind, _, _, _, size = struct.unpack_from(">5BI", data, position)
        position += 9
        if kind == TEXT and position + size <= len(data):
            text = data[position:position + size].split(b"\0")[0]
            text = " ".join(text.decode("utf-8", "replace").split())
            if text.strip("-"):
                found.append(text)
        position += size
    return found


class Picture(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.image = QImage()
        self.hint = ""
        self.setMinimumSize(320, 240)
        self.setAccessibleName("Driver display")

    def show_picture(self, image, hint):
        self.image, self.hint = image, hint
        self.update()

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#000000"))
        if self.image.isNull():
            ScreenView.text(painter, QRectF(self.rect()), self.hint, 10,
                            "#a8b0ac")
            return
        size = self.image.size().scaled(self.size(),
                                        Qt.AspectRatioMode.KeepAspectRatio)
        area = QRectF(0, 0, size.width(), size.height())
        area.moveCenter(QRectF(self.rect()).center())
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(area, self.image)


class DriverDisplay(QWidget):
    """Does nothing while it is closed, and nor does QEMU for its picture"""

    def __init__(self, parent):
        super().__init__(parent, Qt.WindowType.Window, objectName="dim")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setWindowTitle("Driver display")
        self.session = None
        self.watching = None        # the session and number of its screen
        layout = QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 12)
        layout.setVerticalSpacing(4)
        layout.setHorizontalSpacing(12)
        layout.setRowStretch(0, 1)
        layout.setColumnStretch(1, 1)
        self.picture = Picture(self)
        layout.addWidget(self.picture, 0, 0, 1, 2)
        layout.setRowMinimumHeight(1, 6)
        self.lines = {}
        for row, title in enumerate(MESSAGES, 2):
            name = QLabel(title, objectName="soft")
            name.setContentsMargins(12, 0, 0, 0)
            line = QLabel(textFormat=Qt.TextFormat.PlainText)
            line.setMinimumWidth(1)     # Cut off instead of a wider window
            line.setAccessibleName(title)
            layout.addWidget(name, row, 0)
            layout.addWidget(line, row, 1)
            self.lines[title] = line
        self.resize(480, 414)
        self.timer = QTimer(self, interval=500)
        self.timer.timeout.connect(self.ask)

    @staticmethod
    def number(session):
        """Which screen of the model it is, or None"""
        screens = session.board["screens"] if session else []
        return next((i for i, s in enumerate(screens) if s.get("messages")),
                    None)

    def show_session(self, session):
        if self.session:
            self.session.changed.disconnect(self.refresh)
            self.session.screen_updated.disconnect(self.on_updated)
        self.session = session
        if session:
            session.changed.connect(self.refresh)
            session.screen_updated.connect(self.on_updated)
        for line in self.lines.values():
            line.setText("")
        self.watch()
        self.refresh()

    def watch(self):
        """Tell the session whether someone looks"""
        index = self.number(self.session)
        wanted = (self.session, index) if self.isVisible() and \
            index is not None else None
        if wanted != self.watching:
            if self.watching:
                self.watching[0].watch(self.watching[1], False)
            if wanted:
                wanted[0].watch(index, True)
            self.watching = wanted

    def on_updated(self, index):
        if self.watching and index == self.watching[1]:
            self.refresh()

    def refresh(self):
        if not self.isVisible():
            return
        s, index = self.session, self.number(self.session)
        if not s or not s.active or index is None:
            self.timer.stop()
            for line in self.lines.values():
                line.setText("")
            self.picture.show_picture(QImage(), "Off")
            return
        if not self.timer.isActive():
            self.timer.start()
        rfb = s.screens[index] if index < len(s.screens) else None
        image = QImage()
        if rfb and rfb.ready:
            with rfb.lock:
                pixels = rfb.pixels
                # One colour everywhere is a display without a picture
                if pixels[4:] != pixels[:-4]:
                    image = ScreenView.wrap(rfb).copy()
        self.picture.show_picture(image, "No map from the IHU")

    def ask(self):
        s, index = self.session, self.number(self.session)
        if not s or s.state != sessions.RUNNING or index is None:
            return
        path = s.board["screens"][index]["messages"]
        for title, (name, start) in MESSAGES.items():
            def show(value, error, title=title, start=start):
                if s is self.session and s.active:
                    data = b"" if error else bytes.fromhex(value)
                    self.lines[title].setText(" · ".join(texts(data, start)))
            s.execute("qom-get", show, path=path, property=name)

    # The window

    def place(self):
        return bytes(self.saveGeometry().toBase64()).decode()

    def restore(self, saved):
        self.restoreGeometry(base64.b64decode(saved))

    def showEvent(self, event):
        super().showEvent(event)
        self.watch()
        self.refresh()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.timer.stop()
        self.watch()
