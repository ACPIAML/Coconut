import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from . import FIRMWARE, INSTALLED, machines, style
from .window import Window


def main():
    if sys.platform == "win32":
        import ctypes
        # Its own icon in the taskbar, not that of Python
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "Coconut.Emulator")
    app = QApplication(sys.argv)
    app.setApplicationName("Coconut")
    app.setStyle("Fusion")
    font = app.font()
    font.setPointSizeF(10)
    app.setFont(font)
    library = machines.Library()
    style.choose(library.settings.get("appearance"))
    style.apply(app, library.folder)
    if INSTALLED:
        FIRMWARE.mkdir(exist_ok=True)
    window = Window(library)
    window.welcome()
    window.show()
    if library.problems:
        QTimer.singleShot(0, lambda: QMessageBox.warning(
            window, "Coconut", "Some files could not be used:\n\n" +
            "\n".join(library.problems)))
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
