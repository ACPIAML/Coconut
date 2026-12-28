"""Shows a screen of the IHU and turns the mouse into its touch panel."""
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (QBrush, QColor, QImage, QLinearGradient,
                           QPainter, QPen)
from PySide6.QtWidgets import QAbstractButton, QWidget

from . import session as sessions


class PanelButton(QAbstractButton):
    """A button of the IHU below its screen, for as long as it is held"""

    def __init__(self, session, name, key, parent):
        super().__init__(parent)
        self.setAccessibleName(name)
        self.setToolTip(name)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.pressed.connect(lambda: session.press(key, True))
        self.released.connect(lambda: session.press(key, False))

    def paintEvent(self, _):
        """Glossy black like the bezel: only its edge catches the light"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        height = self.height()
        key = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        lit = self.isEnabled() and self.underMouse()
        edge = QLinearGradient(key.topLeft(), key.bottomLeft())
        edge.setColorAt(0, QColor("#8c8c8c" if lit else "#5e5e5e"))
        edge.setColorAt(0.55, QColor("#6a6a6a" if lit else "#444444"))
        edge.setColorAt(1, QColor("#1c1c1c"))
        painter.setPen(QPen(QColor("#e6eae7") if self.hasFocus() else
                            QBrush(edge), max(height * 0.045, 1)))
        painter.setBrush(QColor("#1d1d1d" if self.isDown() else "#0c0c0c"))
        painter.drawRoundedRect(key, height * 0.2, height * 0.2)
        line = QRectF(0, 0, key.width() * 0.46, max(height * 0.075, 1.5))
        line.moveCenter(key.center())
        painter.fillRect(line, QColor("#ffffff" if lit else "#dcdcdc"))


class ScreenView(QWidget):
    # The bezel around a screen with a button, as parts of the screen's width
    SIDE, BELOW = 0.04, 0.19
    BUTTON = 0.3815, 0.09, 0.237, 0.066    # x, y, width, height

    def __init__(self, session, index):
        super().__init__()
        self.session, self.index = session, index
        screen = session.board["screens"][index]
        self.expected = screen["width"], screen["height"]
        self.pressed = False
        self.frames = 0
        self.step = 0
        self.setMinimumSize(240, 240)
        self.setAccessibleName(screen["name"])
        button = screen.get("button")
        self.button = button and PanelButton(session, button["name"],
                                             button["key"], self)
        self.update_button()
        session.changed.connect(self.update_button)
        session.screen_updated.connect(self.on_updated)
        session.screen_resized.connect(self.on_updated)
        session.changed.connect(self.update)
        self.timer = QTimer(self, interval=60)
        self.timer.timeout.connect(self.animate)
        self.timer.start()

    @property
    def rfb(self):
        screens = self.session.screens
        return screens[self.index] if self.index < len(screens) else None

    @property
    def on(self):
        """Until the guest sets up its display, QEMU shows a text instead"""
        r = self.rfb
        return bool(r and r.ready and (r.width, r.height) == self.expected)

    def update_button(self):
        if self.button:
            self.button.setEnabled(
                self.on and self.session.state == sessions.RUNNING)

    def resizeEvent(self, _):
        if self.button:
            area = self.area()
            x, y, width, height = (n * area.width() for n in self.BUTTON)
            self.button.setGeometry(QRectF(
                area.x() + x, area.bottom() + y, width, height).toRect())

    def on_updated(self, index):
        if index == self.index:
            self.update_button()
            self.frames += 1
            self.update()

    def animate(self):
        if not self.on:
            self.step += 1
            self.update()

    def image(self):
        """A copy of the current picture"""
        r = self.rfb
        if not self.on:
            return QImage()
        with r.lock:
            return self.wrap(r).copy()

    @staticmethod
    def wrap(r):
        return QImage(r.pixels, r.width, r.height, r.width * 4,
                      QImage.Format.Format_RGB32)

    def area(self):
        """Where the picture is, in whole pixels of the monitor"""
        ratio = self.devicePixelRatioF()
        width, height = self.width() * ratio, self.height() * ratio
        w, h = self.expected
        side, below = (self.SIDE, self.BELOW) if self.button else (0, 0)
        scale = min(width / (w * (1 + 2 * side)),
                    height / (h + w * (side + below)))
        side, below = side * w * scale, below * w * scale
        w, h = round(w * scale), round(h * scale)
        return QRectF((width - w) // 2 / ratio,
                      ((height - h - side - below) // 2 + side) // 1 / ratio,
                      w / ratio, h / ratio)

    def paint_bezel(self, painter, area):
        width = area.width()
        side = width * self.SIDE
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#0a0a0a"))
        painter.drawRoundedRect(
            area.adjusted(-side, -side, side, width * self.BELOW),
            width * 0.06, width * 0.06)
        painter.restore()

    def paintEvent(self, _):
        painter = QPainter(self)
        area = self.area()
        if self.button:
            self.paint_bezel(painter, area)
        if self.on:
            painter.setRenderHint(
                QPainter.RenderHint.SmoothPixmapTransform)
            r = self.rfb
            with r.lock:
                painter.drawImage(area, self.wrap(r))
        else:
            self.paint_waiting(painter, area)
        if self.session.state == sessions.PAUSED:
            painter.fillRect(area, QColor(0, 0, 0, 150))
            self.text(painter, area, "Paused", 14, "#ffffff")

    def paint_waiting(self, painter, area):
        painter.fillRect(area, QColor("#000000"))
        self.text(painter, area.adjusted(0, -40, 0, -40),
                  self.session.machine.name, 14, "#ffffff")
        state = {sessions.STARTING: "Checking the dumps…",
                 sessions.STOPPING: "Switching off…"}.get(
                     self.session.state, "Waiting for the display to turn on…")
        self.text(painter, area.adjusted(0, 24, 0, 24), state, 10, "#a8b0ac")
        width = min(area.width() * 0.4, 180)
        track = QRectF(area.center().x() - width / 2, area.center().y() - 8,
                       width, 3)
        painter.fillRect(track, QColor("#2b302e"))
        part = width / 3
        position = self.step * 6 % int(width + part) - part
        painter.fillRect(track.intersected(
            QRectF(track.x() + position, track.y(), part, 3)),
            QColor("#4fae8a"))

    @staticmethod
    def text(painter, area, text, size, colour):
        font = painter.font()
        font.setPointSize(size)
        painter.setFont(font)
        painter.setPen(QColor(colour))
        painter.drawText(area, Qt.AlignmentFlag.AlignCenter, text)

    # Touch

    def touch(self, position: QPointF, down):
        area = self.area()
        w, h = self.expected
        x = int((position.x() - area.x()) * w / area.width())
        y = int((position.y() - area.y()) * h / area.height())
        if down and not self.pressed and not (0 <= x < w and 0 <= y < h):
            return              # Beside the screen
        self.pressed = down
        self.rfb.pointer(min(max(x, 0), w - 1), min(max(y, 0), h - 1), down)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.on:
            self.touch(event.position(), True)

    mouseDoubleClickEvent = mousePressEvent

    def mouseMoveEvent(self, event):
        if self.pressed and self.on:
            self.touch(event.position(), True)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.pressed:
            if self.on:
                self.touch(event.position(), False)
            self.pressed = False
