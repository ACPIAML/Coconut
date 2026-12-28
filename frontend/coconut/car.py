"""The page to drive the car that the IHU believes to be in."""
import math
import time

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QFrame,
                               QHBoxLayout, QLabel, QMessageBox, QPushButton,
                               QScrollArea, QSizePolicy, QStackedWidget,
                               QToolTip, QVBoxLayout, QWidget)

from . import style
from .session import OFF, RUNNING

TOP_SPEED = 250
GEARS = (("P", 0, "Park"), ("R", 2, "Reverse"), ("N", 3, "Neutral"),
         ("D", 1, "Drive"))
PARK, DRIVE, REVERSE = 0, 1, 2
IGNITION = ("Abandoned", "Inactive", "Convenience", "Active", "Driving")
SWITCHES = (("night", "Night"), ("locked", "Locked"),
            ("low-fuel", "Low fuel"))
HELP = """What you set here is what the IHU hears from the car. It keeps \
hearing it until you change it.

Drag the needle for the speed, or use the mouse wheel or the arrow keys. In \
park, the car shifts to drive first. Click the headlights, the lock and the \
fuel cap of the car.

Ignition: the climate controls only turn on with Driving. The names of its \
steps are guesses.

Cars only tell the IHU whether there is little fuel left, not how much. The \
average consumption does not change yet."""


def round_pen(colour, width):
    pen = QPen(colour, width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    return pen


class Speedometer(QWidget):
    chosen = Signal(int)
    START, SPAN = 210, 240      # degrees; 0 is on the right

    def __init__(self):
        super().__init__()
        self.speed = 0
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Fixed)
        self.setAccessibleName("Speed")
        self.show_speed(0)

    def sizeHint(self):
        return QSize(230, 210)

    def show_speed(self, speed):
        self.speed = speed
        self.setAccessibleDescription(f"{speed} km/h")
        self.update()

    def choose(self, speed):
        speed = min(max(round(speed), 0), TOP_SPEED)
        if speed != self.speed:
            self.show_speed(speed)
            self.chosen.emit(speed)

    def place(self):
        """The middle and the radius"""
        radius = min(self.width() / 2, self.height() / 1.75) - 4
        return QPointF(self.width() / 2, radius + 4), radius

    def speed_at(self, point):
        middle, _ = self.place()
        angle = math.degrees(math.atan2(middle.y() - point.y(),
                                        point.x() - middle.x()))
        # In the gap at the bottom, the nearer end counts
        gap = (360 - self.SPAN) / 2
        turned = (self.START - angle + gap) % 360 - gap
        return min(max(turned / self.SPAN, 0), 1) * TOP_SPEED

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.choose(self.speed_at(event.position()))

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.MouseButton.LeftButton:
            self.choose(self.speed_at(event.position()))

    def wheelEvent(self, event):
        self.choose(self.speed + event.angleDelta().y() / 24)
        event.accept()

    def keyPressEvent(self, event):
        key = Qt.Key
        steps = {key.Key_Up: 1, key.Key_Right: 1, key.Key_Down: -1,
                 key.Key_Left: -1, key.Key_PageUp: 10, key.Key_PageDown: -10,
                 key.Key_Home: -TOP_SPEED, key.Key_End: TOP_SPEED}
        if event.key() in steps:
            self.choose(self.speed + steps[event.key()])
        else:
            super().keyPressEvent(event)

    def paintEvent(self, _):
        c = {k: QColor(v) for k, v in style.colours().items()}
        main = "accent" if self.isEnabled() else "soft"
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        middle, radius = self.place()
        painter.translate(middle)
        ring = QRectF(-radius + 4, -radius + 4, 2 * radius - 8, 2 * radius - 8)
        part = self.speed / TOP_SPEED
        painter.setPen(round_pen(c["line"], 7))
        painter.drawArc(ring, self.START * 16, -self.SPAN * 16)
        if self.speed:
            painter.setPen(round_pen(c[main], 7))
            painter.drawArc(ring, self.START * 16,
                            round(-self.SPAN * 16 * part))
        font = QFont(self.font())
        font.setPixelSize(max(9, round(radius / 10)))
        painter.setFont(font)
        for speed in range(0, TOP_SPEED + 1, 10):
            angle = math.radians(self.START - self.SPAN * speed / TOP_SPEED)
            way = QPointF(math.cos(angle), -math.sin(angle))
            large = speed % 50 == 0
            painter.setPen(QPen(c["text" if large else "soft"],
                                2 if large else 1))
            painter.drawLine(way * (radius - (22 if large else 17)),
                             way * (radius - 13))
            if large:
                at = way * (radius - 22 - radius / 7)
                painter.drawText(QRectF(at.x() - 20, at.y() - 10, 40, 20),
                                 Qt.AlignmentFlag.AlignCenter, str(speed))
        angle = math.radians(self.START - self.SPAN * part)
        way = QPointF(math.cos(angle), -math.sin(angle))
        painter.setPen(round_pen(c["bad" if self.isEnabled() else "soft"], 3))
        painter.drawLine(QPointF(0, 0), way * (radius - 24))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(c["text"])
        painter.drawEllipse(QPointF(0, 0), 5, 5)
        painter.setPen(c["text"])
        font.setPixelSize(round(radius / 3.4))
        font.setBold(True)
        painter.setFont(font)
        center = Qt.AlignmentFlag.AlignCenter
        painter.drawText(QRectF(-60, radius * 0.2, 120, radius * 0.32),
                         center, str(self.speed))
        font.setPixelSize(max(9, round(radius / 9)))
        font.setBold(False)
        painter.setFont(font)
        painter.setPen(c["soft"])
        painter.drawText(QRectF(-60, radius * 0.5, 120, radius * 0.16),
                         center, "km/h")
        if self.hasFocus():
            painter.resetTransform()
            painter.setPen(QPen(c["accent"], 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(
                .5, .5, -.5, -.5), 6, 6)


class CarView(QWidget):
    """The car from above, on a road that moves. Its parts can be clicked"""
    clicked = Signal(str)       # night, locked or low-fuel
    SIZE = QSize(120, 200)      # in the units of the drawing
    PARTS = (("night", QRectF(28, 14, 64, 26), "Headlights"),
             ("locked", QRectF(43, 84, 34, 38), "Lock"),
             ("low-fuel", QRectF(74, 138, 26, 26), "Fuel cap"))

    def __init__(self):
        super().__init__()
        self.values = {}
        self.way = 0.0          # how far the road has moved
        self.last = 0
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Fixed)
        # The switches below do the same and have names
        self.setAccessibleName("Picture of the car")
        self.timer = QTimer(self, interval=33)
        self.timer.timeout.connect(self.move_road)

    def sizeHint(self):
        return QSize(230, 230)

    def show_values(self, values, moving):
        self.values = dict(values)
        if moving and values["speed"]:
            if not self.timer.isActive():
                self.last = time.monotonic()
                self.timer.start()
        else:
            self.timer.stop()
        self.update()

    def move_road(self):
        now = time.monotonic()
        speed = self.values["speed"]
        if self.values["gear"] == REVERSE:
            speed = -speed
        # Slower than in reality, or the lines would seem to stand still
        self.way = (self.way + speed * (now - self.last) * 1.2) % 40
        self.last = now
        if self.isVisible():
            self.update()

    def scale(self):
        return min(self.width() / self.SIZE.width(),
                   self.height() / self.SIZE.height())

    def part_at(self, point):
        scale = self.scale()
        point = QPointF((point.x() - self.width() / 2) / scale + 60,
                        point.y() / scale)
        for name, area, title in self.PARTS:
            if area.contains(point):
                return name, title
        return None, ""

    def mousePressEvent(self, event):
        name, _ = self.part_at(event.position())
        if name and event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(name)

    def mouseMoveEvent(self, event):
        name, title = self.part_at(event.position())
        if name:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            QToolTip.showText(event.globalPosition().toPoint(), title, self)
        else:
            self.unsetCursor()
            QToolTip.hideText()

    def paintEvent(self, _):
        if not self.values:
            return
        night, locked = self.values["night"], self.values["locked"]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(self.rect()), 8, 8)
        painter.setClipPath(clip)
        painter.fillRect(self.rect(), QColor("#14181c" if night
                                             else "#6f7678"))
        scale = self.scale()
        painter.translate(self.width() / 2, 0)
        painter.scale(scale, scale)
        painter.setPen(QPen(QColor("#59626a" if night else "#e8ebea"), 3))
        y = self.way - 40
        while y < 200:
            for x in (-55, 55):
                painter.drawLine(QPointF(x, y), QPointF(x, y + 20))
            y += 40
        painter.translate(-60, 0)
        none = Qt.PenStyle.NoPen
        painter.setPen(none)
        if night:
            painter.setBrush(QColor(255, 236, 170, 60))
            for x in (40, 80):
                beam = QPainterPath(QPointF(x, 28))
                beam.lineTo(x - 22, -10)
                beam.lineTo(x + 22, -10)
                beam.closeSubpath()
                painter.drawPath(beam)
        painter.setBrush(QColor("#15181a"))         # wheels
        for x in (26, 87):
            for y in (46, 136):
                painter.drawRoundedRect(QRectF(x, y, 7, 24), 3, 3)
        body = QPainterPath(QPointF(60, 20))
        body.cubicTo(86, 20, 92, 28, 92, 50)
        body.lineTo(92, 160)
        body.cubicTo(92, 180, 86, 184, 60, 184)
        body.cubicTo(34, 184, 28, 180, 28, 160)
        body.lineTo(28, 50)
        body.cubicTo(28, 28, 34, 20, 60, 20)
        painter.setPen(QPen(QColor("#173a4c"), 1))
        painter.setBrush(QColor("#2f6f8f" if self.isEnabled()
                                else "#66757c"))
        painter.drawPath(body)
        painter.setPen(none)
        painter.setBrush(QColor("#16242c"))         # windows
        for points in (((35, 76), (85, 76), (80, 88), (40, 88)),
                       ((40, 146), (80, 146), (85, 160), (35, 160)),
                       ((33, 80), (37, 90), (37, 144), (33, 154)),
                       ((87, 80), (83, 90), (83, 144), (87, 154))):
            window = QPainterPath(QPointF(*points[0]))
            for point in points[1:]:
                window.lineTo(*point)
            window.closeSubpath()
            painter.drawPath(window)
        for x in (21, 92):
            painter.setBrush(QColor("#2a5f7a"))
            painter.drawEllipse(QRectF(x, 74, 7, 5))
        painter.setBrush(QColor("#fff0b0" if night else "#d5dcde"))
        painter.drawRoundedRect(QRectF(32, 27, 15, 6), 3, 3)
        painter.drawRoundedRect(QRectF(73, 27, 15, 6), 3, 3)
        painter.setBrush(QColor("#ff4a3d" if night else "#8d2f29"))
        painter.drawRoundedRect(QRectF(33, 176, 14, 5), 2, 2)
        painter.drawRoundedRect(QRectF(73, 176, 14, 5), 2, 2)
        painter.setBrush(QColor("#ffb32e" if self.values["low-fuel"]
                                else "#1f5068"))
        painter.drawEllipse(QPointF(87, 165), 4, 4)
        white = QColor("#ffffff")
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(round_pen(white, 2.6))
        shackle = QPainterPath(QPointF(54, 104))
        shackle.lineTo(54, 98)
        shackle.arcTo(QRectF(54, 92, 12, 12), 180, -180)
        if locked:
            shackle.lineTo(66, 104)
        painter.drawPath(shackle)
        painter.setPen(none)
        painter.setBrush(white)
        painter.drawRoundedRect(QRectF(50, 103, 20, 14), 3, 3)


class CarPage(QWidget):
    name, title = "car", "Car"

    def __init__(self):
        super().__init__()
        self.session = None
        self.stack = QStackedWidget()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.stack)
        none = QLabel("No car for this model", objectName="soft",
                      wordWrap=True, alignment=Qt.AlignmentFlag.AlignCenter)
        none.setContentsMargins(16, 16, 16, 16)
        self.stack.addWidget(none)
        scroll = QScrollArea(widgetResizable=True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.stack.addWidget(scroll)
        page = QWidget(objectName="page")
        scroll.setWidget(page)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 10)
        layout.setSpacing(8)

        self.status = QLabel(objectName="soft", wordWrap=True)
        about = QPushButton("Help")
        about.clicked.connect(lambda: QMessageBox.information(
            self, "Car", HELP))
        row = QHBoxLayout()
        row.addWidget(self.status, 1)
        row.addWidget(about)
        layout.addLayout(row)

        self.controls = QWidget()
        layout.addWidget(self.controls)
        layout.addStretch(1)
        inner = QVBoxLayout(self.controls)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(10)
        self.meter = Speedometer()
        self.meter.chosen.connect(self.drive)
        inner.addWidget(self.meter)

        self.gears = QButtonGroup(self)
        row = QHBoxLayout()
        row.setSpacing(6)
        for letter, number, name in GEARS:
            button = QPushButton(letter, objectName="gear", checkable=True,
                                 toolTip=name)
            button.setAccessibleName(name)
            button.setMinimumWidth(30)
            self.gears.addButton(button, number)
            row.addWidget(button, 1)
        self.gears.idClicked.connect(self.shift)
        inner.addLayout(row)

        self.view = CarView()
        self.view.clicked.connect(
            lambda name: self.set(name, not self.session.car[name]))
        inner.addWidget(self.view)
        row = QHBoxLayout()
        self.switches = {}
        for name, title in SWITCHES:
            box = QCheckBox(title)
            box.clicked.connect(lambda on, n=name: self.set(n, on))
            self.switches[name] = box
            row.addWidget(box)
        row.addStretch(1)
        inner.addLayout(row)

        self.ignition = QComboBox()
        self.ignition.addItems(IGNITION)
        self.ignition.setAccessibleName("Ignition")
        self.ignition.activated.connect(
            lambda i: self.set("usage-mode", i))
        row = QHBoxLayout()
        row.addWidget(QLabel("Ignition"))
        row.addWidget(self.ignition, 1)
        inner.addLayout(row)
        self.refresh()

    def restyle(self):
        self.meter.update()

    def show_session(self, session):
        if self.session is not session:
            if self.session:
                self.session.changed.disconnect(self.refresh)
            self.session = session
            if session:
                session.changed.connect(self.refresh)
        self.refresh()

    def refresh(self):
        s = self.session
        there = bool(s and s.car_board)
        self.stack.setCurrentIndex(1 if there else 0)
        if not there:
            self.view.timer.stop()
            return
        self.controls.setEnabled(not s.car_missing)
        if s.car_missing:
            text = "Not in this QEMU build"
        elif s.state == OFF:
            text = "Applies at the next start"
        else:
            text = ""
        self.status.setText(text)
        self.meter.show_speed(s.car["speed"])
        self.gears.button(s.car["gear"]).setChecked(True)
        self.view.show_values(s.car, s.state == RUNNING)
        for name, box in self.switches.items():
            box.setChecked(s.car[name])
        self.ignition.setCurrentIndex(s.car["usage-mode"])

    def set(self, name, value):
        self.session.set_car(name, value)
        self.refresh()

    def drive(self, speed):
        if speed and self.session.car["gear"] == PARK:
            self.session.set_car("gear", DRIVE)
        self.set("speed", speed)

    def shift(self, gear):
        if gear == PARK:
            self.session.set_car("speed", 0)
        self.set("gear", gear)
