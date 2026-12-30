"""Programs inside Windows CE: the window's end of agent/agent.c.

QEMU starts that small program in the guest and connects the two. The messages
are described in its source.
"""
import itertools
import ntpath
from pathlib import Path
import struct

from PySide6.QtCore import QObject, QTimer, Signal

from . import ROOT, package

(HELLO, WRITE, READ, LIST, MKDIR, DELETE, RUN, KILL,
 PROCESSES, SHARED) = range(1, 11)
EV_HELLO, EV_EXIT, EV_DEBUG, EV_CRASH, EV_OUTPUT = range(1, 6)
HEAD = struct.Struct("<III")
CHUNK = 128 * 1024
RUN_DEBUG = 1
WORK = r"\Temp\Coconut"
INSTALLER = WORK + r"\qt-install.exe"
QT = r"\HDD3\Qt"
WAIT = "wait"               # a step that is only a pause
ARBITER_SECONDS = INSTALL_SECONDS = 120
NOT_SENT = 5                # exit code of qt-install.exe
INSTALL, REMOVE = 1, 2      # its requests
# What the home screen prints when it takes a new app. After the second kind,
# which is for the first app since power on, the page does not show it
PAGE = "FavKey_AppPane::NotifyQtApplicationUpdate "
ADDED, FIRST = PAGE + "APP_PANE_ONE Add", PAGE + "UPDATE_APP_PANE_ALL"
PAGE_SECONDS = 10
REPEAT_SECONDS = 15

ERRORS = {
    2: "the file, or a DLL it needs, was not found",
    3: "the folder was not found",
    5: "access was denied",
    8: "Windows CE is out of memory",
    14: "Windows CE is out of memory",
    32: "the file is in use",
    39: "there is no space left",
    87: "a parameter was not accepted",
    112: "there is no space left",
    126: "a DLL it needs was not found",
    127: "a function it needs is missing in a DLL",
    182: "a function it needs is missing in a DLL",
    193: "it is not a program for this Windows CE",
    1392: "the file is damaged",
}
EXCEPTIONS = {
    0xc0000005: "access violation", 0xc000001d: "illegal instruction",
    0xc0000094: "division by zero", 0xc00000fd: "stack overflow",
    0x80000002: "misaligned access", 0xe06d7363: "unhandled C++ exception",
}


class AgentError(Exception):
    pass


def explain(code):
    return ERRORS.get(code, "Windows CE refused") + f" (error {code})"


def text(value):
    data = value.encode("utf-16-le")
    return struct.pack("<I", len(data) // 2) + data


def u32(*values):
    return struct.pack(f"<{len(values)}I", *(v & 0xffffffff for v in values))


def program_problem(path):
    """Why Windows CE on this kind of IHU cannot run a file, or None"""
    try:
        with open(path, "rb") as f:
            start = f.read(4096)
    except OSError as error:
        return error.strerror
    if start[:2] != b"MZ" or len(start) < 64:
        return "it is not a program"
    pe, = struct.unpack_from("<I", start, 60)
    if start[pe:pe + 4] != b"PE\0\0" or len(start) < pe + 94:
        return "it is not a program"
    machine, = struct.unpack_from("<H", start, pe + 4)
    system, = struct.unpack_from("<H", start, pe + 92)
    if machine not in (0x1c0, 0x1c2, 0x1c4):
        return "it was not built for an ARM processor"
    if system != 9:
        return "it was built for another Windows, not for Windows CE"
    return None


class Program:
    def __init__(self, pid, path):
        self.pid, self.path = pid, path
        self.name = ntpath.basename(path)
        self.crashed = False
        self.stopped = False    # by the user
        self.replaced = False   # by a newer copy


class Agent(QObject):
    """Work is written as generators: they yield (operation, data) and get the
    data of the answer, or an AgentError. (WAIT, milliseconds) is a pause."""
    changed = Signal()
    started = Signal()          # the guest's end can take requests
    printed = Signal(str)       # for the log
    note = Signal(str)          # for the user's attention

    def __init__(self, send, parent=None):
        super().__init__(parent)
        self.send = send
        self.reset()

    def reset(self):
        """The guest has been switched off, or starts again"""
        self.ready = False
        self.buffer = bytearray()
        self.replies = {}
        self.ids = itertools.count(1)
        self.programs = {}
        self.busy = ""
        self.partial = {}
        self.last_exit = {}     # by path
        self.early = []
        self.page = ""          # the last such line
        self.page_changes = 0
        self.page_works = False # an app has appeared on it since power on
        self.changed.emit()

    def state(self):
        """For a snapshot, to be used by restore()"""
        return {"ready": self.ready, "buffer": self.buffer.hex(),
                "programs": {pid: p.path for pid, p in self.programs.items()},
                "page": self.page, "page_works": self.page_works}

    def restore(self, state):
        """The guest is as it was then. Nothing may be on its way to it"""
        self.reset()
        self.ready = state.get("ready", False)
        # The rest of a message may follow
        self.buffer += bytes.fromhex(state.get("buffer", ""))
        self.programs = {int(pid): Program(int(pid), path) for pid, path
                         in state.get("programs", {}).items()}
        self.page = state.get("page", "")
        self.page_works = state.get("page_works", False)
        self.changed.emit()

    def watch(self, line):
        """A line of the IHU's log"""
        if PAGE in line:
            self.page = line
            self.page_changes += 1

    # Messages

    def request(self, operation, data, reply):
        """reply(error code, data) is called with the answer"""
        name = next(self.ids)
        self.replies[name] = reply
        self.send(HEAD.pack(len(data), name, operation) + data)

    def shared_memory(self, name, lock, offset, size, reply, data=b""):
        """Read shared memory of the IHU's programs, then write data there.
        lock is the name of the mutex for it"""
        self.request(SHARED, text(name) + text(lock) + u32(offset, size) +
                     data, reply)

    def feed(self, data):
        self.buffer += data
        while len(self.buffer) >= HEAD.size:
            size, name, code = HEAD.unpack_from(self.buffer)
            if len(self.buffer) < HEAD.size + size:
                return
            body = bytes(self.buffer[HEAD.size:HEAD.size + size])
            del self.buffer[:HEAD.size + size]
            if name:
                self.replies.pop(name, lambda *_: None)(code, body)
            else:
                self.event(code, body)

    def event(self, kind, body):
        if kind == EV_HELLO:
            rest = bytes(self.buffer)
            self.reset()        # Answers to an earlier start never come
            self.buffer += rest
            self.ready = True
            self.changed.emit()
            self.started.emit()
            return
        pid, = struct.unpack_from("<I", body)
        program = self.programs.get(pid)
        if not program:
            # Its thread may report before the answer that it was started
            self.early.append((kind, body))
            return
        if kind == EV_DEBUG:
            self.print(program, body[8:].decode("utf-16-le", "replace"))
        elif kind == EV_OUTPUT:
            self.print(program, body[4:].decode("cp1252", "replace"))
        elif kind == EV_CRASH:
            _, code, where, base, address = struct.unpack_from("<5I", body)
            what = EXCEPTIONS.get(code, f"exception {code:#010x}")
            if code == 0xc0000005:
                what += f" at address {address:#010x}"
            inside = f" ({program.name}+{where - base:#x})" \
                if 0 <= where - base < 1 << 26 else ""
            program.crashed = True
            self.say(program, f"Crashed: {what}, in the instruction at "
                     f"{where:#010x}{inside}")
        elif kind == EV_EXIT:
            code, = struct.unpack_from("<i", body, 4)
            del self.programs[pid]
            self.last_exit[program.path] = code
            how = "crashed" if program.crashed else \
                "was stopped" if program.stopped else f"ended with code {code}"
            self.say(program, how.capitalize())
            self.partial.pop(pid, None)
            if not program.replaced:
                self.note.emit(f"{program.name} {how}")
            self.changed.emit()

    def print(self, program, value):
        value = self.partial.get(program.pid, "") + value.replace("\r", "")
        *lines, self.partial[program.pid] = value.split("\n")
        for line in lines:
            self.printed.emit(f"[{program.name}] {line}")

    def say(self, program, line):
        """A line of our own, after what the program has not finished"""
        rest = self.partial.pop(program.pid, "")
        self.print(program, (rest + "\n" if rest else "") + line + "\n")

    # Work

    def work(self, title, steps):
        """Do the steps of a generator, one job at a time"""
        if not self.ready:
            self.note.emit("Windows CE is still starting")
            return False
        if self.busy:
            self.note.emit(f"Still busy: {self.busy}")
            return False
        self.busy = title
        self.changed.emit()

        def end(message=None):
            self.busy = ""
            if message:
                self.printed.emit(f"[Coconut] {message}")
                self.note.emit(message)
            self.changed.emit()

        def answered(code, data):
            try:
                if code:
                    following = steps.throw(AgentError(explain(code)))
                else:
                    following = steps.send(data)
            except StopIteration as result:
                end(result.value)
            except (AgentError, package.PackageError, OSError) as error:
                end(f"{title} failed: {error}")
            else:
                operation, data = following
                if operation == WAIT:
                    ids = self.ids      # Another one after a restart
                    QTimer.singleShot(data, self, lambda: ids is self.ids and
                                      answered(0, b""))
                else:
                    self.request(operation, data, answered)

        answered(0, None)
        return True

    def make_folder(self, path):
        parts = path.strip("\\").split("\\")
        for i in range(len(parts)):
            yield MKDIR, text("\\" + "\\".join(parts[:i + 1]))

    def upload(self, data, path):
        for offset in range(0, max(len(data), 1), CHUNK):
            yield WRITE, text(path) + u32(offset) + data[offset:offset + CHUNK]

    def copy(self, files):
        """files: a list of (file here, its path in Windows CE)"""
        for folder in dict.fromkeys(ntpath.dirname(to) for _, to in files):
            yield from self.make_folder(folder)
        for source, to in files:
            try:
                yield from self.upload(Path(source).read_bytes(), to)
            except AgentError as error:
                raise AgentError(f"{ntpath.basename(to)}: {error}") from None

    def launch(self, path, arguments="", debug=True):
        self.last_exit.pop(path, None)
        output = f"{WORK}\\output-{next(self.ids)}.txt"
        yield from self.make_folder(WORK)
        try:
            data = yield RUN, (text(path) + u32(RUN_DEBUG if debug else 0) +
                               text(arguments) + text(output))
        except AgentError as error:
            raise AgentError(f"{ntpath.basename(path)}: {error}") from None
        program = Program(struct.unpack("<I", data)[0], path)
        self.programs[program.pid] = program
        early, self.early = self.early, []
        for kind, body in early:
            self.event(kind, body)
        return f"{program.name} is running" if program.pid in self.programs \
            else None

    def end_running(self, path):
        """A file cannot be replaced while it runs"""
        for program in list(self.programs.values()):
            if program.path.lower() == path.lower():
                program.stopped = program.replaced = True
                yield KILL, u32(program.pid)

    # What the window offers

    def run(self, files, program, arguments=""):
        """Copy files, given as (file here, path below the folder), and start
        the program among them"""
        problem = program_problem(program)
        if problem:
            self.note.emit(f"{Path(program).name} cannot run: {problem}")
            return False
        folder = f"{WORK}\\{Path(program).stem}"

        def steps():
            target = next(f"{folder}\\{to}" for source, to in files
                          if Path(source) == Path(program))
            yield from self.end_running(target)
            yield from self.copy([(source, f"{folder}\\{to}")
                                  for source, to in files])
            return (yield from self.launch(target, arguments))
        return self.work(f"Starting {Path(program).name}", steps())

    def exists(self, path):
        try:
            # Nothing found is not always an error
            return bool((yield LIST, text(path)))
        except AgentError:
            return False

    def processes(self):
        data = yield PROCESSES, b""
        names, pos = set(), 0
        while pos < len(data):
            size, = struct.unpack_from("<I", data, pos + 8)
            pos += 12 + size * 2
            names.add(data[pos - size * 2:pos].decode("utf-16-le").lower())
        return names

    def install(self, path):
        """Have QtArbiter install the packages in a ZIP or folder"""
        def steps():
            packages = package.load(path)
            for item in packages:
                yield from self.install_package(item)
            names = " and ".join(p.name for p in packages)
            return f"{names} {'is' if len(packages) == 1 else 'are'} installed"
        return self.work(f"Installing {Path(path).name}", steps())

    def install_package(self, item):
        for second in range(ARBITER_SECONDS):
            if "qtarbiter.exe" in (yield from self.processes()):
                break
            if not second:
                self.note.emit("Waiting for QtArbiter to start")
            yield WAIT, 1000
        else:
            raise AgentError("QtArbiter is not running")
        if not (yield from self.exists(QT)):
            raise AgentError("the IHU's hard disk has no folder for apps "
                             f"({QT})")
        archive = f"{QT}\\.coconut-{item.id[2:]}.zip"
        folder = f"{QT}\\{item.id}"
        app = folder + "\\app\\ManifestFile.ini"
        yield from self.copy([(ROOT / "agent" / "qt-install.exe", INSTALLER)])
        # An update of an app that is on the page changes nothing there
        changes = not self.page_works or not (yield from self.exists(app))
        before = self.page_changes
        yield from self.install_archive(item, archive, app)
        for _ in range(PAGE_SECONDS * 5 if changes else 0):
            if self.page_changes != before:
                break
            yield WAIT, 200
        # The log can miss lines, so without one the first app counts as hidden
        if FIRST in self.page or not (self.page or self.page_works):
            yield from self.ask_arbiter(REMOVE, item.id, archive)
            for _ in range(INSTALL_SECONDS):
                yield WAIT, 1000
                # It renames the folder first, and is busy until that is gone
                if not (yield from self.exists(folder)) and \
                        not (yield from self.exists(folder + ".del")):
                    break
            yield from self.install_archive(item, archive, app)
        self.page_works = True
        version = f", version {item.version}" if item.version else ""
        self.printed.emit(f"[{item.name}] Installed as {item.id}{version}")

    def ask_arbiter(self, kind, name, archive):
        for _ in range(ARBITER_SECONDS // 2):
            yield from self.launch(INSTALLER, f"{kind} {name} {archive}")
            while running := next((p for p in self.programs.values()
                                   if p.path == INSTALLER), None):
                running.replaced = True     # Its end is of no interest
                yield WAIT, 200
            code = self.last_exit.get(INSTALLER)
            if code != NOT_SENT:
                break
            # Just after its start it does not listen to requests yet
            yield WAIT, 2000
        if code:
            yield DELETE, text(archive)
            raise AgentError("QtArbiter did not take the request "
                             f"(code {code})")

    def install_archive(self, item, archive, app):
        # QtArbiter deletes the archive when it has unpacked it
        for second in range(INSTALL_SECONDS):
            if second % REPEAT_SECONDS == 0:
                # It refuses requests while it is busy, also with this one
                if not (yield from self.exists(archive)):
                    yield from self.upload(item.archive(), archive)
                yield from self.ask_arbiter(INSTALL, item.id, archive)
            yield WAIT, 1000
            if (yield from self.exists(archive)):
                continue
            try:
                found = yield READ, text(app) + u32(0, 1 << 17)
            except AgentError:
                continue
            if found == item.manifest:
                return
        raise AgentError(f"QtArbiter did not finish installing {item.name} "
                         f"within {INSTALL_SECONDS} seconds. See the log")

    def stop(self, pid):
        self.programs[pid].stopped = True
        self.request(KILL, u32(pid), lambda code, _: code and self.note.emit(
            f"Not stopped: {explain(code)}"))


def selection(paths):
    """What to do with dropped or chosen files. Returns (program, files) for
    Agent.run(), or raises AgentError."""
    paths = [Path(p) for p in paths]
    files = []
    for path in paths:
        if path.is_dir():
            files += [(p, str(p.relative_to(path)).replace("/", "\\"))
                      for p in sorted(path.rglob("*")) if p.is_file()]
        else:
            files.append((path, path.name))
    # Those in subfolders belong to the program, but are not the program
    programs = [source for source, to in files
                if "\\" not in to and to.lower().endswith(".exe")]
    if len(programs) != 1:
        raise AgentError("No program (*.exe) found"
                         if not programs else "Choose one program, not "
                                              f"{len(programs)}")
    size = sum(p.stat().st_size for p, _ in files)
    if size > 256 << 20:
        raise AgentError(f"{size >> 20} MB is too large for the memory of "
                         "Windows CE. Use a USB stick")
    return programs[0], files
