"""Work that would block the window."""
import threading

from PySide6.QtCore import QObject, Signal


class Task(QObject):
    """Work outside the window's thread. done(result, problem) is emitted
    there, and Qt delivers it in the window's thread."""
    done = Signal(object, str)

    def __init__(self, work, receiver):
        super().__init__()
        self.work = work
        self.done.connect(receiver)
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        try:
            result, problem = self.work(), ""
        except Exception as error:      # Shown to the user
            result, problem = None, str(error) or type(error).__name__
        try:
            self.done.emit(result, problem)
        except RuntimeError:
            pass                        # The program is ending
