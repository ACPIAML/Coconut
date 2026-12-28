"""The window with the snapshots of a machine."""
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMessageBox,
                               QPushButton, QVBoxLayout)

from . import images
from .session import OFF, FAILED, ask_bridge


class Snapshots(QDialog):
    def __init__(self, session, parent):
        super().__init__(parent)
        self.session = session
        self.found, self.problem = [], ""
        self.setWindowTitle(f"Snapshots of {session.machine.name}")
        self.setMinimumSize(460, 360)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(10)
        layout.addWidget(QLabel(
            "Saves the running IHU and its disks, so that you can return to "
            "this moment.",
            objectName="soft", wordWrap=True))
        row = QHBoxLayout()
        self.name = QLineEdit(maxLength=60, placeholderText="Name")
        self.name.setAccessibleName("Name of the new snapshot")
        self.name.textChanged.connect(self.update_buttons)
        self.name.returnPressed.connect(self.save)
        row.addWidget(self.name, 1)
        self.save_button = QPushButton("Save now", autoDefault=False)
        self.save_button.clicked.connect(self.save)
        row.addWidget(self.save_button)
        layout.addLayout(row)
        self.list = QListWidget(objectName="snapshots")
        self.list.setAccessibleName("Snapshots")
        self.list.currentRowChanged.connect(self.update_buttons)
        self.list.itemDoubleClicked.connect(lambda _: self.load())
        layout.addWidget(self.list, 1)
        self.state = QLabel(objectName="soft", wordWrap=True)
        layout.addWidget(self.state)
        row = QHBoxLayout()
        self.load_button = QPushButton("Load", objectName="primary",
                                       autoDefault=False)
        self.load_button.clicked.connect(self.load)
        self.delete_button = QPushButton("Delete…", autoDefault=False)
        self.delete_button.clicked.connect(self.delete)
        close = QPushButton("Close", autoDefault=False)
        close.clicked.connect(self.reject)
        row.addWidget(self.load_button)
        row.addWidget(self.delete_button)
        row.addStretch()
        row.addWidget(close)
        layout.addLayout(row)
        session.changed.connect(self.update_buttons)
        self.refresh()

    def refresh(self, chosen=None):
        problem = ""
        try:
            self.found = ask_bridge(
                self.session.library,
                snapshots=self.session.changes)["snapshots"]
        except OSError as error:
            self.found, problem = [], str(error)
        self.list.clear()
        for entry in self.found:
            time = datetime.fromtimestamp(entry["time"])
            item = QListWidgetItem(
                f"{entry['name']}\n{time:%Y-%m-%d %H:%M}, "
                f"{images.size_text(entry['size'])}")
            self.list.addItem(item)
            if entry["name"] == chosen:
                self.list.setCurrentItem(item)
        if self.found and self.list.currentRow() < 0:
            self.list.setCurrentRow(0)
        self.name.setText(self.new_name())
        self.problem = problem or ("" if self.found else "No snapshots yet")
        self.update_buttons()

    def new_name(self):
        base = result = f"{datetime.now():%Y-%m-%d %H.%M}"
        used, n = {e["name"] for e in self.found}, 2
        while result in used:
            result, n = f"{base} ({n})", n + 1
        return result

    def chosen(self):
        row = self.list.currentRow()
        return self.found[row] if 0 <= row < len(self.found) else None

    def update_buttons(self, *_):
        s = self.session
        obstacle = s.snapshot_obstacle()
        off = s.state in (OFF, FAILED)
        name = self.name.text().strip()
        taken = any(e["name"] == name for e in self.found)
        self.name.setEnabled(not off and not obstacle)
        self.save_button.setEnabled(not off and not obstacle and bool(name)
                                    and not taken)
        usable = bool(self.chosen()) and not obstacle
        self.load_button.setEnabled(usable)
        self.load_button.setText("Start from here" if off else "Load")
        self.delete_button.setEnabled(usable)
        self.state.setText(
            s.task or obstacle or
            ("This name is taken"
             if taken and not off else self.problem))

    def save(self):
        if self.save_button.isEnabled():
            name = self.name.text().strip()
            self.session.save_snapshot(name, lambda: self.refresh(name))

    def load(self):
        entry = self.chosen()
        if not entry or not self.load_button.isEnabled():
            return
        problem = self.session.snapshot_mismatch(entry)
        if problem:
            QMessageBox.warning(self, "Snapshots", problem)
            return
        answer = QMessageBox.question(
            self, "Snapshots", f"Load “{entry['name']}”?\n\nEverything since "
                               "then is lost, unless it is in another "
                               "snapshot.")
        if answer == QMessageBox.StandardButton.Yes:
            self.accept()
            self.session.load_snapshot(entry)

    def delete(self):
        entry = self.chosen()
        answer = QMessageBox.question(
            self, "Snapshots", f"Delete “{entry['name']}”?\n\nThis cannot be "
                               "undone.")
        if answer != QMessageBox.StandardButton.Yes:
            return
        if self.session.active:
            self.session.delete_snapshot(entry["name"], self.refresh)
            return
        try:
            ask_bridge(self.session.library, delete=entry["name"],
                       changes=self.session.changes)
        except OSError as error:
            QMessageBox.warning(self, "Snapshots", f"Not deleted: {error}")
        self.refresh()

    def done(self, result):
        self.session.changed.disconnect(self.update_buttons)
        super().done(result)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Delete and self.delete_button.isEnabled():
            self.delete()
        else:
            super().keyPressEvent(event)
