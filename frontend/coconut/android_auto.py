"""Android Auto on an IHU from a car that has it switched off.

The programs of the IHU share the car configuration in memory. The helper in
Windows CE changes one byte of it after each start. The value of the car is
kept to put it back in a snapshot, or if the IHU has saved the changed one.
"""
from PySide6.QtCore import QObject, QTimer

INTERVAL = 500
STEADY = 60         # The IHU loads its settings more than once while it starts
MISSING = 2         # Nothing has made the memory yet
BUSY = 170


class AndroidAuto(QObject):
    def __init__(self, session):
        super().__init__(session)
        self.session = session
        self.timer = QTimer(self, interval=INTERVAL)
        self.timer.timeout.connect(self.look)
        self.waiting, self.steady, self.told = False, 0, None

    @property
    def board(self):
        s = self.session
        return s.library.boards.get(s.machine.board, {}).get("android_auto")

    def begin(self):
        """The guest's end is ready"""
        machine = self.session.machine
        self.waiting, self.steady, self.told = False, 0, None
        if self.board and (machine.android_auto or machine.car_android_auto):
            self.timer.start()

    def look(self):
        agent, board = self.session.agent, self.board
        if not agent.ready:
            self.timer.stop()
        elif not self.waiting:
            self.waiting = True
            agent.shared_memory(board["memory"], board["lock"],
                                board["configuration"], board["byte"] + 1,
                                self.arrived)

    def arrived(self, code, data):
        self.waiting = False
        if code:
            if code not in (MISSING, BUSY):
                self.timer.stop()
                self.session.add_line("[Coconut] Android Auto could not be "
                                      f"changed (error {code})")
            return
        if not data[0]:
            return              # Not loaded yet
        session, board = self.session, self.board
        machine, value = session.machine, data[board["byte"]]
        if machine.android_auto:
            wanted = value if value in board["on"] else board["on"][-1]
        else:
            wanted = machine.car_android_auto if value in board["on"] \
                else value
        if value == wanted:
            self.steady += 1
            if self.steady >= STEADY:
                self.timer.stop()
            return
        self.steady = 0
        if machine.android_auto and machine.car_android_auto != value:
            machine.car_android_auto = value
            session.library.save(machine)
        self.waiting = True
        session.agent.shared_memory(
            board["memory"], board["lock"],
            board["configuration"] + board["byte"], 1,
            lambda code, _: self.changed(code, wanted), bytes([wanted]))

    def changed(self, code, value):
        self.waiting = False
        if not code and self.told != value:
            self.told = value
            self.session.add_line(
                "[Coconut] Android Auto is " +
                ("on" if value in self.board["on"] else "off, as in the car"))
