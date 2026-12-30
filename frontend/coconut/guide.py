"""Shows the explanations and pictures that come with an IHU model."""
from collections import defaultdict
from pathlib import Path
from string import Template

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import (QColor, QGuiApplication, QPainter, QPainterPath,
                           QPen, QPixmap)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QGridLayout, QLabel,
                               QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from . import machines, style


def svg_colours(highlight):
    """Pictures name colours of the window, such as $text, and its $font.
    $fill_NAME and $stroke_NAME stand out for the storage entry that is
    explained."""
    c = style.colours()
    values = defaultdict(lambda: c["text"], c)
    values["font"] = QGuiApplication.font().family()
    for name in machines.storage_names():
        chosen = name == highlight
        values[f"fill_{name}"] = c["chosen" if chosen else "panel"]
        values[f"stroke_{name}"] = c["accent" if chosen else "line"]
    return values


class Picture(QWidget):
    """An SVG drawing in the window's colours, or a photo"""
    WIDEST = 640

    def __init__(self, path, highlight="", description="", widest=WIDEST):
        super().__init__()
        self.widest = widest
        self.renderer = self.pixmap = None
        self.setAccessibleName(description)
        if Path(path).suffix.lower() == ".svg":
            source = Template(Path(path).read_text(encoding="utf-8"))
            self.renderer = QSvgRenderer(QByteArray(
                source.safe_substitute(svg_colours(highlight)).encode()))
            self.natural = self.renderer.defaultSize()
        else:
            self.pixmap = QPixmap(str(path))
            self.natural = self.pixmap.size()
        policy = QSizePolicy(QSizePolicy.Policy.Expanding,
                             QSizePolicy.Policy.Fixed)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setMaximumWidth(widest)

    @property
    def usable(self):
        return not self.natural.isEmpty()

    def heightForWidth(self, width):
        width = min(width, self.widest)
        return round(width * self.natural.height() / self.natural.width())

    def sizeHint(self):
        return QSize(self.widest, self.heightForWidth(self.widest))

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing |
                               QPainter.RenderHint.SmoothPixmapTransform)
        size = self.natural.scaled(self.size(),
                                   Qt.AspectRatioMode.KeepAspectRatio)
        area = QRectF(0, 0, size.width(), size.height())
        if self.renderer:
            self.renderer.render(painter, area)
        else:
            # With an edge, as a picture of a screen looks like a part of ours
            edge = QPainterPath()
            edge.addRoundedRect(area.adjusted(1, 1, -1, -1), 8, 8)
            painter.setClipPath(edge)
            painter.drawPixmap(area, self.pixmap, QRectF(self.pixmap.rect()))
            painter.setClipping(False)
            painter.setPen(QPen(QColor(style.colours()["soft"]), 1.5))
            painter.drawPath(edge)


def words(text, name=""):
    label = QLabel(text, objectName=name, wordWrap=True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setMaximumWidth(Picture.WIDEST)
    return label


def heading(text):
    label = QLabel(text, objectName="part")
    label.setContentsMargins(0, 10, 0, 0)
    return label


def add_pictures(layout, pictures):
    """Pictures that are missing or damaged are left out"""
    for entry in pictures:
        path = machines.picture_path(entry.get("file", ""))
        caption = entry.get("caption", "")
        if not path:
            continue
        try:
            picture = Picture(path, entry.get("highlight", ""), caption)
        except (OSError, ValueError):
            continue
        if not picture.usable:
            continue
        box = QVBoxLayout()
        box.setSpacing(4)
        box.addWidget(picture)
        if caption:
            box.addWidget(words(caption, "soft"))
        layout.addLayout(box)


def add_steps(layout, steps):
    """Numbered instructions"""
    grid = QGridLayout()
    grid.setHorizontalSpacing(12)
    grid.setVerticalSpacing(2)
    grid.setColumnStretch(1, 1)
    for i, step in enumerate(steps):
        number = QLabel(str(i + 1), objectName="number")
        number.setFixedSize(24, 24)
        number.setAlignment(Qt.AlignmentFlag.AlignCenter)
        grid.addWidget(number, i * 3, 0, 2, 1, Qt.AlignmentFlag.AlignTop)
        grid.addWidget(words(step.get("title", ""), "section"), i * 3, 1)
        grid.addWidget(words(step.get("text", "")), i * 3 + 1, 1)
        grid.setRowMinimumHeight(i * 3 + 2, 10)
    layout.addLayout(grid)


class GuideDialog(QDialog):
    """How to get dumps. The first picture is on the page that opens this"""

    def __init__(self, title, guide, parent):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(700, 640)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 14)
        area = QScrollArea(widgetResizable=True)
        content = QWidget(objectName="page")
        self.column = QVBoxLayout(content)
        self.column.setContentsMargins(24, 20, 24, 12)
        self.column.setSpacing(14)
        add_steps(self.column, guide.get("get", []))
        add_pictures(self.column, guide.get("pictures", [])[1:])
        add_checks(self.column, guide)
        self.column.addStretch()
        area.setWidget(content)
        outer.addWidget(area)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self.buttons.setContentsMargins(24, 0, 24, 0)
        self.buttons.rejected.connect(self.reject)
        outer.addWidget(self.buttons)


def add_checks(layout, guide):
    if guide.get("checks"):
        layout.addWidget(heading("What a good dump looks like"))
        layout.addWidget(words("\n".join(
            f"•  {line}" for line in guide["checks"])))
    if guide.get("tip"):
        layout.addWidget(words(guide["tip"], "soft"))
