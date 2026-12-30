"""Colours, style sheet and icons, for light and dark mode."""
from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import (QColor, QGuiApplication, QIcon, QPainter, QPalette,
                           QPixmap)
from PySide6.QtSvg import QSvgRenderer

LIGHT = {
    "window": "#f4f5f4", "side": "#e9ebe9", "panel": "#ffffff",
    "line": "#d6dad7", "text": "#1d2421", "soft": "#5d6963",
    "accent": "#1f6f54", "accent_hover": "#185c45", "on_accent": "#ffffff",
    "hover": "#dfe4e0", "chosen": "#d3e3db",
    "good": "#23865f", "warn": "#94600a", "bad": "#b3372c",
}
DARK = {
    "window": "#1b1e1d", "side": "#151817", "panel": "#242827",
    "line": "#383e3b", "text": "#e6eae7", "soft": "#9ba69f",
    "accent": "#4fae8a", "accent_hover": "#63c09c", "on_accent": "#0c1a14",
    "hover": "#2d3331", "chosen": "#28433a",
    "good": "#58c497", "warn": "#dba74c", "bad": "#ee7d70",
}

SHEET = """
QMainWindow, QDialog, QMessageBox { background: %(window)s; }
QWidget { color: %(text)s; }
QToolTip { background: %(panel)s; color: %(text)s; border: 1px solid %(line)s; }
#side { background: %(side)s; border-right: 1px solid %(line)s; }
#side QListWidget { background: transparent; border: 0; outline: 0; }
#head { border-bottom: 1px solid %(line)s; }
#title { font-size: 13pt; font-weight: 600; }
#brand { font-size: 11pt; font-weight: 600; }
#section { font-weight: 600; }
#part { font-size: 11pt; font-weight: 600; }
#good { color: %(good)s; font-weight: 600; }
#number { background: %(chosen)s; border-radius: 12px; font-weight: 600; }
#foot { border-top: 1px solid %(line)s; }
#soft { color: %(soft)s; }
#warn { color: %(warn)s; }
#bad { color: %(bad)s; }
#card, #panel { background: %(panel)s; border: 1px solid %(line)s;
              border-radius: 8px; }
#error { background: %(panel)s; border: 1px solid %(bad)s; border-radius: 8px; }
#toast { background: %(text)s; color: %(window)s; border-radius: 8px;
         padding: 8px 14px; }
QScrollArea, #page { background: transparent; border: 0; }
QPushButton, QToolButton { background: transparent; border: 1px solid transparent;
    border-radius: 6px; padding: 5px 10px; }
QToolButton { padding: 6px; }
QToolButton::menu-indicator { image: none; }
QToolButton:checked:disabled { background: transparent; }
QPushButton { background: %(panel)s; border-color: %(line)s; }
QPushButton:hover, QToolButton:hover { background: %(hover)s; }
QPushButton:pressed, QToolButton:pressed, QToolButton:checked {
    background: %(chosen)s; }
QPushButton:focus, QToolButton:focus { border-color: %(accent)s; }
QPushButton:disabled { color: %(soft)s; }
QPushButton#primary { background: %(accent)s; color: %(on_accent)s;
    border-color: %(accent)s; font-weight: 600; padding: 5px 16px; }
QPushButton#primary:hover { background: %(accent_hover)s; }
QPushButton#primary:focus { border-color: %(text)s; }
QPushButton#primary:disabled { background: %(line)s; color: %(soft)s;
    border-color: %(line)s; }
QPushButton#gear { font-size: 11pt; font-weight: 600; padding: 6px 0; }
QPushButton#gear:checked { background: %(accent)s; color: %(on_accent)s;
    border-color: %(accent)s; }
QPushButton#gear:checked:disabled { background: %(line)s; color: %(soft)s;
    border-color: %(line)s; }
QPushButton#gear:checked:focus { border-color: %(text)s; }
QPushButton#flat { background: transparent; border-color: transparent;
    text-align: left; }
QPushButton#flat:hover { background: %(hover)s; }
QPushButton#flat:focus { border-color: %(accent)s; }
QLineEdit, QComboBox, QSpinBox { background: %(panel)s; border: 1px solid %(line)s;
    border-radius: 6px; padding: 5px 8px; min-height: 18px;
    selection-background-color: %(accent)s;
    selection-color: %(on_accent)s; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus { border-color: %(accent)s; }
QSpinBox { padding-right: 8px; }
QCheckBox { spacing: 8px; }
QCheckBox::indicator, #values::indicator {
    width: 14px; height: 14px; border-radius: 4px;
    border: 1px solid %(soft)s; background: %(panel)s; }
QCheckBox::indicator:checked, #values::indicator:checked {
    background: %(accent)s; border-color: %(accent)s; image: url(%(check)s); }
QCheckBox::indicator:focus { border-color: %(text)s; }
QCheckBox::indicator:disabled { border-color: %(line)s; }
QCheckBox:disabled { color: %(soft)s; }
QSpinBox::up-button, QSpinBox::down-button { width: 0; }
QProgressBar { background: %(line)s; border: 0; border-radius: 3px;
    max-height: 6px; }
QProgressBar::chunk { background: %(accent)s; border-radius: 3px; }
QComboBox::drop-down { border: 0; width: 24px; }
QComboBox::down-arrow { image: url(%(arrow)s); width: 12px; height: 12px; }
QComboBox QAbstractItemView, QMenu { background: %(panel)s;
    border: 1px solid %(line)s; padding: 4px;
    selection-background-color: %(chosen)s; selection-color: %(text)s; }
QMenu::item { padding: 6px 28px 6px 12px; border-radius: 4px; }
QMenu::item:selected { background: %(chosen)s; }
QMenu::indicator { width: 12px; height: 12px; margin-left: 8px; }
QMenu::indicator:checked { image: url(%(tick)s); }
QMenu::item:disabled { color: %(soft)s; }
QMenu::separator { height: 1px; background: %(line)s; margin: 4px 6px; }
#snapshots { background: %(panel)s; border: 1px solid %(line)s;
    border-radius: 6px; padding: 4px; outline: 0; }
#snapshots::item { padding: 7px 8px; border-radius: 4px; }
#snapshots::item:selected { background: %(chosen)s; color: %(text)s; }
#values { background: transparent; border: 1px solid %(line)s;
    border-radius: 6px; padding: 4px; outline: 0; }
#values::item { padding: 2px 6px; }
#values::item:selected { background: %(chosen)s; color: %(text)s; }
#debugger, #dim { background: %(window)s; }
#debugger #values { border: 0; padding: 0; }
#line { background: %(line)s; border: 0; }
#values QHeaderView::section { background: transparent; }
#tabs { background: transparent; }
#tabs::tab { background: transparent; color: %(soft)s; border: 0;
    border-bottom: 2px solid transparent; padding: 10px 6px 8px 6px;
    margin-right: 0; }
#tabs::tab:hover { color: %(text)s; }
#tabs::tab:selected { color: %(text)s; font-weight: 600;
    border-bottom-color: %(accent)s; }
#tabs::tab:focus { background: %(hover)s; }
#tabs::scroller { width: 44px; }
#tabs QToolButton { background: %(panel)s; border: 0; border-radius: 0;
    padding: 0; }
#tabs QToolButton::left-arrow { image: url(%(left)s); width: 14px;
    height: 14px; }
#tabs QToolButton::right-arrow { image: url(%(right)s); width: 14px;
    height: 14px; }
#panel QPlainTextEdit { background: transparent; border: 0;
    font-family: "Cascadia Mono", Consolas, "DejaVu Sans Mono", monospace;
    font-size: 9pt; selection-background-color: %(accent)s;
    selection-color: %(on_accent)s; }
QSplitter::handle, QAbstractScrollArea::corner { background: transparent; }
QScrollBar:vertical { background: transparent; width: 11px; margin: 2px; }
QScrollBar:horizontal { background: transparent; height: 11px; margin: 2px; }
QScrollBar::handle { background: %(line)s; border-radius: 3px;
    min-height: 28px; min-width: 28px; }
QScrollBar::handle:hover { background: %(soft)s; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
"""

# On a grid of 24 units, drawn as lines unless noted
ICONS = {
    "add": '<path d="M12 5v14M5 12h14"/>',
    "start": '<path d="M8 5l11 7-11 7z" fill="currentColor"/>',
    "power": '<path d="M12 3v9M6.6 6.8a8 8 0 1 0 10.8 0"/>',
    "pause": '<path d="M9 5v14M15 5v14"/>',
    "restart": '<path d="M20 11a8 8 0 1 0-1.6 6M20 5v6h-6"/>',
    "camera": '<path d="M4 8h3.5L9 5.5h6L16.5 8H20v11H4z"/>'
              '<circle cx="12" cy="13" r="3.2"/>',
    "usb": '<path d="M8 10V4h8v6M10.500 7h.01M13.500 7h.01"/>'
           '<path d="M6 10h12v7a3 3 0 0 1-3 3H9a3 3 0 0 1-3-3z"/>',
    "app": '<path d="M4 5h16v14H4zM4 9h16M8 12.500l2.500 2-2.500 2M13 16.500h3"/>',
    "snapshot": '<path d="M4.500 8.500A8.500 8.500 0 1 1 3.500 12M4 4v4.500h4.500"/>'
                '<path d="M12 7.500V12l3 2"/>',
    "panel": '<path d="M4 5h16v14H4zM14 5v14M16.500 9h1M16.500 12h1"/>',
    "more": '<path d="M5.500 12h.01M12 12h.01M18.500 12h.01" '
            'stroke-width="3"/>',
    "console": '<path d="M4 5h16v14H4zM4 14h16M7 16.500h3"/>',
    "into": '<path d="M12 4v10M8 10.500l4 4 4-4"/>'
            '<circle cx="12" cy="19" r="1.2" fill="currentColor"/>',
    "over": '<path d="M4.500 13a7.500 7.500 0 0 1 14.500-1.500M19.500 6.500v5h-5"/>'
            '<circle cx="12" cy="19" r="1.2" fill="currentColor"/>',
    "out": '<path d="M12 15V5M8 8.500l4-4 4 4"/>'
           '<circle cx="12" cy="19" r="1.2" fill="currentColor"/>',
    "close": '<path d="M6 6l12 12M18 6L6 18"/>',
    "save": '<path d="M12 4v11M7.500 11l4.500 4.500 4.500-4.500M5 20h14"/>',
    "left": '<path d="M15 5l-7 7 7 7"/>',
    "right": '<path d="M9 5l7 7-7 7"/>',
    "down": '<path d="M5 9l7 7 7-7"/>',
    "check": '<path d="M5 12.500l5 5 9-11" stroke-width="3"/>',
    "unknown": '<path d="M8 9a4 4 0 1 1 6 3.400c-1.400.8-2 1.500-2 3'
               'M12 19.500h.01"/>',
    "coconut": '<g stroke="none"><circle cx="12" cy="12" r="9.5" '
               'fill="#5a3b28"/><circle cx="12" cy="12" r="7.2" '
               'fill="#f6f1e7"/><circle cx="12" cy="12" r="4.3" '
               'fill="#bfe0d2"/></g>',
}


SCHEMES = {"system": Qt.ColorScheme.Unknown, "light": Qt.ColorScheme.Light,
           "dark": Qt.ColorScheme.Dark}
NAMES = {"system": "Same as the system", "light": "Light", "dark": "Dark"}
chosen = "system"


def choose(name):
    """One of SCHEMES. Unknown names can come from a newer version"""
    global chosen
    chosen = name if name in SCHEMES else "system"
    # Also for the title bar and the system's own dialogs
    QGuiApplication.styleHints().setColorScheme(SCHEMES[chosen])


def colours():
    if chosen != "system":
        return DARK if chosen == "dark" else LIGHT
    dark = QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
    return DARK if dark else LIGHT


def svg(name, colour):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
            f'fill="none" stroke="{colour}" stroke-width="1.8" '
            f'stroke-linecap="round" stroke-linejoin="round">'
            f'{ICONS[name].replace("currentColor", colour)}</svg>')


def icon(name, colour="text"):
    result = QIcon()
    c = colours()
    for mode, key in ((QIcon.Mode.Normal, colour),
                      (QIcon.Mode.Disabled, "line")):
        renderer = QSvgRenderer(QByteArray(svg(name, c[key]).encode()))
        for size in (20, 30, 40, 64):
            pixmap = QPixmap(size, size)
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            renderer.render(painter)
            painter.end()
            result.addPixmap(pixmap, mode)
    return result


def drawing(name, size, ratio=1.0):
    """An icon in any size, for a screen with this many pixels for each unit"""
    pixmap = QPixmap(round(size * ratio), round(size * ratio))
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(QByteArray(svg(name, colours()["text"]).encode())).render(
        painter)
    painter.end()
    pixmap.setDevicePixelRatio(ratio)
    return pixmap


def apply(app, folder):
    c = colours()
    # A style sheet takes images only from files
    files = {}
    for name, drawing, key in (("arrow", "down", "soft"),
                               ("left", "left", "text"),
                               ("right", "right", "text"),
                               ("check", "check", "on_accent"),
                               ("tick", "check", "accent")):
        path = folder / "cache" / f"{name}-{c[key][1:]}.svg"
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(svg(drawing, c[key]), encoding="utf-8")
        files[name] = path.as_posix()
    palette = QPalette()
    for role, key in ((QPalette.ColorRole.Window, "window"),
                      (QPalette.ColorRole.Base, "panel"),
                      (QPalette.ColorRole.Button, "panel"),
                      (QPalette.ColorRole.Text, "text"),
                      (QPalette.ColorRole.WindowText, "text"),
                      (QPalette.ColorRole.ButtonText, "text"),
                      (QPalette.ColorRole.PlaceholderText, "soft"),
                      (QPalette.ColorRole.Highlight, "accent"),
                      (QPalette.ColorRole.HighlightedText, "on_accent")):
        palette.setColor(role, QColor(c[key]))
    app.setPalette(palette)
    app.setStyleSheet(SHEET % {**c, **files})
