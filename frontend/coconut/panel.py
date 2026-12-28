"""The panel next to the screen, with a tab for each of its pages."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QStackedWidget, QTabBar,
                               QToolButton, QVBoxLayout)

from . import style


class SidePanel(QFrame):
    """A page is a widget with these:

    name                    to remember which one was open
    title                   on its tab
    show_session(session)   another machine was chosen, or None
    restyle()               the colours have changed
    """
    closed = Signal()

    def __init__(self, *pages):
        super().__init__(objectName="panel")
        self.setMinimumWidth(230)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        head = QHBoxLayout()
        head.setContentsMargins(8, 0, 4, 0)
        self.tabs = QTabBar(objectName="tabs", expanding=False,
                            drawBase=False, usesScrollButtons=True)
        self.tabs.setElideMode(Qt.TextElideMode.ElideNone)
        self.tabs.setAccessibleName("Side panel")
        head.addWidget(self.tabs, 1)
        self.close_button = QToolButton(toolTip="Hide this panel")
        self.close_button.setAccessibleName("Hide this panel")
        self.close_button.clicked.connect(self.closed)
        head.addWidget(self.close_button)
        layout.addLayout(head)
        line = QFrame(objectName="line")
        line.setFixedHeight(1)
        layout.addWidget(line)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)
        self.tabs.currentChanged.connect(self.stack.setCurrentIndex)
        self.pages = pages
        for page in pages:
            self.stack.addWidget(page)
            self.tabs.addTab(page.title)
        self.restyle()

    @property
    def current(self):
        return self.pages[self.tabs.currentIndex()].name

    def open(self, name):
        """Unknown names are ignored, as they can come from a newer version"""
        for i, page in enumerate(self.pages):
            if page.name == name:
                self.tabs.setCurrentIndex(i)

    def show_session(self, session):
        for page in self.pages:
            page.show_session(session)

    def restyle(self):
        self.close_button.setIcon(style.icon("close"))
        for page in self.pages:
            page.restyle()
