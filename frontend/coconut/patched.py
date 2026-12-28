"""The window for a start with files replaced in the Windows CE image."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDialog,
                               QFileDialog, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from . import images, machines, nk
from .task import Task

NAME, FILE, STATUS = range(3)
READY = "Ready"


def is_kernel(path):
    try:
        with open(path, "rb") as f:
            start = f.read(0x44)
    except OSError:
        return False
    return start[:7] == b"B000FF\n" or start[0x40:0x44] == b"ECEC"


class Picker(QDialog):
    """Choose one of the files in the image"""

    def __init__(self, entries, title, parent):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumSize(420, 460)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(10)
        self.filter = QLineEdit(placeholderText="Search", clearButtonEnabled=True)
        self.filter.setAccessibleName("Search the files in the image")
        self.filter.textChanged.connect(self.show_matching)
        layout.addWidget(self.filter)
        self.list = QListWidget(objectName="snapshots")
        self.list.setAccessibleName("Files in the image")
        for entry in sorted(entries, key=lambda e: e.name.lower()):
            item = QListWidgetItem(
                f"{entry.name}, {images.size_text(entry.size)}")
            item.setData(Qt.ItemDataRole.UserRole, entry)
            self.list.addItem(item)
        self.list.itemDoubleClicked.connect(lambda _: self.accept())
        self.list.currentItemChanged.connect(self.update_button)
        layout.addWidget(self.list, 1)
        row = QHBoxLayout()
        row.addStretch()
        cancel = QPushButton("Cancel", autoDefault=False)
        cancel.clicked.connect(self.reject)
        self.choose = QPushButton("Choose", objectName="primary", default=True)
        self.choose.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(self.choose)
        layout.addLayout(row)
        self.show_matching("")

    def show_matching(self, text):
        first = None
        for i in range(self.list.count()):
            item = self.list.item(i)
            item.setHidden(text.strip().lower() not in item.text().lower())
            if not item.isHidden() and first is None:
                first = item
        self.list.setCurrentItem(first)
        self.update_button()

    def update_button(self, *_):
        self.choose.setEnabled(self.list.currentItem() is not None)

    def entry(self):
        item = self.list.currentItem()
        return item and item.data(Qt.ItemDataRole.UserRole)


class PatchedStart(QDialog):
    def __init__(self, library, machine, parent):
        super().__init__(parent)
        self.library, self.machine = library, machine
        self.kernel = machine.kernel
        self.patches = [dict(p) for p in machine.patches]
        self.image, self.problem, self.task = None, "", None
        self.closed = False
        self.setWindowTitle("Start with patched files")
        self.setMinimumSize(640, 440)
        self.setAcceptDrops(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(10)
        layout.addWidget(QLabel(
            "Replaces files of the Windows CE image for this start only. Your "
            "dumps are not changed. Windows starts from the beginning instead "
            "of from its startup snapshot, so this takes longer.",
            objectName="soft", wordWrap=True))
        row = QHBoxLayout()
        row.addWidget(QLabel("Image:"))
        self.kernel_name = QLabel()
        self.kernel_name.setTextFormat(Qt.TextFormat.PlainText)
        self.kernel_name.setMinimumWidth(60)
        row.addWidget(self.kernel_name, 1)
        self.stock_button = self.button("Use the eMMC’s", self.use_stock)
        self.kernel_button = self.button("Choose an NK file…",
                                         self.choose_kernel)
        row.addWidget(self.stock_button)
        row.addWidget(self.kernel_button)
        layout.addLayout(row)
        self.table = QTableWidget(0, 3, objectName="values")
        self.table.setAccessibleName("Replaced files")
        self.table.setHorizontalHeaderLabels(
            ["In the image", "Replace with", "Status"])
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(NAME, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(FILE, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(STATUS, QHeaderView.ResizeMode.Interactive)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft |
                                   Qt.AlignmentFlag.AlignVCenter)
        self.table.setColumnWidth(NAME, 170)
        self.table.setColumnWidth(STATUS, 170)
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.table.setWordWrap(False)       # or it would cut off the end
        self.table.itemChanged.connect(self.toggled)
        self.table.itemSelectionChanged.connect(self.update_buttons)
        layout.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.add_button = self.button("Add…", self.choose_files)
        self.save_button = self.button("Save original…", self.save_original)
        self.save_button.setToolTip(
            "Get a file out of the image, for example to edit it")
        self.remove_button = self.button("Remove", self.remove)
        for button in (self.add_button, self.save_button, self.remove_button):
            row.addWidget(button)
        row.addStretch()
        layout.addLayout(row)
        self.forget = QCheckBox("Do not save to the disks during this run",
                                checked=not machine.keep_patched)
        layout.addWidget(self.forget)
        row = QHBoxLayout()
        self.state = QLabel(objectName="soft", wordWrap=True)
        row.addWidget(self.state, 1)
        row.addWidget(self.button("Cancel", self.reject))
        self.start_button = QPushButton("Start patched", objectName="primary",
                                        default=True)
        self.start_button.clicked.connect(self.accept)
        row.addWidget(self.start_button)
        layout.addLayout(row)
        self.load()

    @staticmethod
    def button(text, action):
        button = QPushButton(text, autoDefault=False)
        button.clicked.connect(lambda: action())
        return button

    # The image

    def load(self):
        self.close_image()
        self.problem = ""
        self.kernel_name.setText(self.kernel or "The one on the eMMC")
        self.kernel_name.setToolTip(self.kernel)
        library, machine, kernel = self.library, self.machine, self.kernel

        def loaded(image, problem):
            if self.closed or kernel != self.kernel:
                if image:
                    image.__exit__()
                return
            self.image, self.problem, self.task = image, problem, None
            self.fill()

        self.task = Task(lambda: machines.open_kernel(library, machine,
                                                      kernel), loaded)
        self.fill()

    def close_image(self):
        if self.image:
            self.image.__exit__()
        self.image = None

    def use_stock(self):
        self.kernel = ""
        self.load()

    def choose_kernel(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Windows CE image", self.kernel,
            "Images (*.bin *.nb0 *.img);;All files (*)")
        if path:
            self.kernel = str(Path(path))
            self.load()

    # The files

    def status(self, patch):
        if not self.image:
            return ""
        entry = self.image.find(patch["name"], patch["module"])
        if not entry:
            return "Not in this image"
        try:
            nk.check(self.image, entry, Path(patch["path"]).read_bytes())
        except FileNotFoundError:
            return "File is missing"
        except OSError as error:
            return error.strerror or str(error)
        except nk.NkError as error:
            return str(error)
        return READY

    def fill(self, chosen=None):
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.patches))
        self.states = [self.status(p) for p in self.patches]
        for i, (patch, status) in enumerate(zip(self.patches, self.states)):
            name = QTableWidgetItem(patch["name"])
            name.setFlags(name.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            name.setCheckState(Qt.CheckState.Checked if patch["on"]
                               else Qt.CheckState.Unchecked)
            for column, item in ((NAME, name),
                                 (FILE, QTableWidgetItem(patch["path"])),
                                 (STATUS, QTableWidgetItem(status))):
                item.setToolTip(item.text())
                self.table.setItem(i, column, item)
        self.table.blockSignals(False)
        if chosen is not None and self.patches:
            self.table.selectRow(min(chosen, len(self.patches) - 1))
        self.update_buttons()

    def toggled(self, item):
        if item.column() == NAME:
            self.patches[item.row()]["on"] = \
                item.checkState() == Qt.CheckState.Checked
            self.update_buttons()

    def rows(self):
        return sorted({i.row() for i in self.table.selectedIndexes()})

    def update_buttons(self):
        ready = self.image is not None
        used = [s for p, s in zip(self.patches, self.states) if p["on"]]
        wrong = sum(s != READY for s in used)
        self.stock_button.setVisible(bool(self.kernel))
        self.add_button.setEnabled(ready)
        self.save_button.setEnabled(ready)
        self.remove_button.setEnabled(bool(self.rows()))
        self.start_button.setEnabled(
            ready and not wrong and bool(used or self.kernel))
        if self.task:
            text = "Reading the image…"
        elif self.problem:
            text = self.problem
        elif wrong:
            text = f"{wrong} of the chosen files cannot be used"
        elif not used and not self.kernel:
            text = "Add a file or choose an image"
        else:
            text = ""
        self.state.setText(text)

    def choose_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Replacement files")
        self.add(paths)

    def add(self, paths):
        """Files take the place of those with the same name"""
        for path in paths:
            path = str(Path(path))
            entry = self.image.find(Path(path).name)
            if not entry:
                picker = Picker(self.image.entries,
                                f"What does {Path(path).name} replace?", self)
                if picker.exec() != QDialog.DialogCode.Accepted:
                    continue
                entry = picker.entry()
            patch = {"name": entry.name, "module": entry.module,
                     "path": path, "on": True}
            for i, old in enumerate(self.patches):
                if (old["name"], old["module"]) == (entry.name, entry.module):
                    self.patches[i] = patch
                    break
            else:
                self.patches.append(patch)
        self.fill()

    def remove(self):
        rows = self.rows()
        for row in reversed(rows):
            del self.patches[row]
        self.fill(rows[0] if rows else None)

    def save_original(self):
        rows, entry = self.rows(), None
        if len(rows) == 1:
            patch = self.patches[rows[0]]
            entry = self.image.find(patch["name"], patch["module"])
        if not entry:
            picker = Picker(self.image.entries, "Save original", self)
            if picker.exec() != QDialog.DialogCode.Accepted:
                return
            entry = picker.entry()
        path, _ = QFileDialog.getSaveFileName(self, "Save original",
                                              entry.name)
        if not path:
            return
        try:
            Path(path).write_bytes(self.image.extract(entry))
        except (OSError, nk.NkError) as error:
            QMessageBox.warning(self, "Coconut", f"Not saved: {error}")
            return
        self.fill()             # It can be one of the replacements
        self.state.setText(f"Saved {entry.name}")

    def dragEnterEvent(self, event):
        if self.image and any(u.isLocalFile() for u in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        event.acceptProposedAction()
        paths = [u.toLocalFile() for u in event.mimeData().urls()
                 if u.isLocalFile()]
        if len(paths) == 1 and is_kernel(paths[0]):
            self.kernel = str(Path(paths[0]))
            self.load()
        else:
            self.add(p for p in paths if Path(p).is_file())

    # The end

    def accept(self):
        if self.start_button.isEnabled():
            super().accept()

    def done(self, result):
        """The choices are kept for the next time, also without a start"""
        self.closed = True
        self.close_image()
        self.machine.kernel, self.machine.patches = self.kernel, self.patches
        self.machine.keep_patched = not self.forget.isChecked()
        super().done(result)
