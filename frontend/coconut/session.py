"""One running machine: the bridge process, QMP and the screens."""
import codecs
from collections import deque
import itertools
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time

from PySide6.QtCore import QObject, Qt, QTimer, Signal

from . import bridge, engine, images, machines, messages, usb
from .agent import Agent
from .android_auto import AndroidAuto
from .execution import Debugger
from .rfb import Rfb

OFF, STARTING, RUNNING, PAUSED, STOPPING, FAILED = range(6)
SHUT_DOWN_SECONDS = 60      # it needs about 25
STATE_NAMES = ["Off", "Starting", "Running", "Paused", "Stopping", "Failed"]
LOG_LINES = 50000
TRAFFIC_LINES = 20000
TRAFFIC_INTERVAL = 200      # ms
# The bootloader takes this on the debug serial port, and then says so
FULL_START = b"FORCE\x02\x06\x77"
# What the car tells the IHU, as QEMU has it at first
CAR = {"usage-mode": 3, "gear": 0, "speed": 0, "locked": False,
       "night": False, "low-fuel": False}
FULL_START_MARK = "loading flag"
FULL_START_SECONDS = 10
# The bootloader and the crash debugger also end lines with \r alone
LINE_END = re.compile(r"\r*\n\r*|\r+(?=[^\r\n])")


def bridge_command(settings):
    if engine.native(settings):
        return engine.helper("bridge", Path(bridge.__file__).resolve())
    script = str(Path(bridge.__file__).resolve())
    if sys.platform != "win32":
        return ["python3", "-u", script]
    where = ["-d", settings["wsl"]] if settings.get("wsl") else []
    # The script's folder as current directory saves translating the path
    return ["wsl.exe", *where, "--cd", str(Path(script).parent), "--exec",
            "python3", "-u", "bridge.py"]


def bridge_environment(settings):
    return engine.environment() if engine.native(settings) else None


def ask_bridge(library, **request):
    """Something that needs no running machine. Raises OSError"""
    if name := request.get("snapshots") or request.get("changes"):
        engine.bring_changes(library.settings, name)
    request = json.dumps(request).encode()
    try:
        done = subprocess.run(
            bridge_command(library.settings), timeout=30, capture_output=True,
            env=bridge_environment(library.settings),
            input=bridge.HEADER.pack(bridge.CONTROL, len(request)) + request,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired as error:
        raise OSError("WSL does not answer") from error
    if done.returncode or not done.stdout.startswith(bridge.MAGIC):
        raise OSError(Session.wsl_error(done.stdout + done.stderr))
    answer = done.stdout[len(bridge.MAGIC) + bridge.HEADER.size:]
    answer = json.loads(answer) if answer else {}
    if "failed" in answer:
        raise OSError(answer["failed"])
    return answer


def discard_changes(library, machine):
    """Forget what a machine has written. Raises OSError"""
    name = library.changes(machine)
    ask_bridge(library, discard=name)
    if engine.native(library.settings):
        # Else those in WSL would come back, see engine.bring_changes()
        Path(bridge.changes_folder(name)).mkdir(parents=True, exist_ok=True)
CAPTURE = "coconut-capture"         # the name in QEMU


class Session(QObject):
    """Signals are emitted by the reading thread too: Qt delivers those later,
    in the thread of the window."""
    changed = Signal()
    logged = Signal(str)
    unfinished = Signal()       # the last line of the log has changed
    note = Signal(str)
    talked = Signal(list)       # messages with the sub-CPU
    screen_resized = Signal(int)
    screen_updated = Signal(int)
    _received = Signal(int, bytes)
    _finished = Signal(str)

    def __init__(self, library, machine, parent=None):
        super().__init__(parent)
        self.library, self.machine = library, machine
        self.state, self.error = OFF, ""
        self.started_at = 0
        self.process = None
        self.screens = []
        self.watched = set()        # those of the hidden screens to show
        self.log = deque(maxlen=LOG_LINES)
        self.partial = ""
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self.hardware_log = None
        self.command = []
        self.messages = b""
        self.qmp_buffer = b""
        self.qmp_ready = False
        self.replies = {}
        self.ids = itertools.count(1)
        self.usb = {}               # at most one: there is only one port
        self.usb_busy = False
        self.jobs = {}
        self.task = ""          # saving or loading a snapshot
        self.stop_after = False
        self.snapshot = None    # to start from
        self.with_patches = False
        self.patched = []       # descriptions of what is replaced in CE
        self.lock = threading.Lock()
        self.agent = Agent(lambda data: self.send(bridge.AGENT, data), self)
        self.agent.note.connect(self.note)
        self.agent.printed.connect(self.add_line)
        self.agent.changed.connect(self.changed)
        self.android_auto = AndroidAuto(self)
        self.agent.started.connect(self.android_auto.begin)
        self._received.connect(self.receive)
        self._finished.connect(self.finish)
        self.awake = QTimer(self, interval=16,
                            timerType=Qt.TimerType.PreciseTimer)
        self.awake.timeout.connect(self.keep_awake)
        self.killer = QTimer(self, interval=4000, singleShot=True)
        self.killer.timeout.connect(self.kill)
        self.can_shut_down = self.shutting_down = False
        self.full_start = QTimer(self, interval=200)
        self.full_start.timeout.connect(self.ask_full_start)
        self.full_start_until = 0
        self.debug_switches, self.debug_button = 0, False
        self.debug_found = False
        self.car = dict(CAR)
        self.car_missing = False
        self.traffic = deque(maxlen=TRAFFIC_LINES)
        self.traffic_missing = False
        self.listener = QTimer(self, interval=TRAFFIC_INTERVAL)
        self.listener.timeout.connect(self.listen)
        self.capture = ""       # file for the internet traffic
        self.debugger = Debugger(self)

    @property
    def board(self):
        return self.library.boards[self.machine.board]

    @property
    def state_name(self):
        return STATE_NAMES[self.state]

    @property
    def changes(self):
        return self.library.changes(self.machine)

    @property
    def read_only(self):
        """Whether what the IHU writes is forgotten"""
        return self.machine.read_only or \
            self.with_patches and not self.machine.keep_patched

    @property
    def shut_down_mark(self):
        return self.board.get("shutdown")

    @property
    def active(self):
        return self.state in (STARTING, RUNNING, PAUSED, STOPPING)

    def set_state(self, state):
        if state != self.state:
            self.state = state
            self.changed.emit()

    # Starting and ending

    def start(self, snapshot=None, patched=False):
        if self.active:
            return
        self.snapshot = snapshot
        self.with_patches = patched
        self.patched = []
        self.jobs.clear()
        self.task, self.stop_after = "", False
        self.error, self.messages, self.qmp_buffer = "", b"", b""
        self.qmp_ready, self.screens = False, []
        self.replies.clear()
        self.usb.clear()
        self.usb_busy = False
        self.agent.reset()
        self.log.clear()
        self.traffic.clear()
        self.partial = ""
        self.debug_found = self.car_missing = self.traffic_missing = False
        self.can_shut_down = self.shutting_down = False
        self.debugger.reset()
        self.decoder.reset()
        self.started_at = time.monotonic()
        self.set_state(STARTING)
        threading.Thread(target=self.work, daemon=True).start()

    def work(self):
        """The reading thread, from preparing to the end of QEMU"""
        error = ""
        process = None
        try:
            request = machines.prepare(self.library, self.machine,
                                       self.with_patches)
            self.patched = request["patched"]
            for line in self.patched:
                self.add_line(f"[Coconut] For this start, {line}")
            if engine.bring_changes(self.library.settings, request["changes"]):
                self.note.emit("Copied the saved changes from WSL")
            request["paused"] = bool(self.snapshot)
            request["args"] += self.debug_arguments()
            self.screens = [self.make_screen(i)
                            for i in range(len(request["screens"]))]
            process = subprocess.Popen(
                bridge_command(self.library.settings), stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                env=bridge_environment(self.library.settings),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            start = process.stdout.read(len(bridge.MAGIC))
            if start != bridge.MAGIC:
                raise machines.SetupError(self.wsl_error(
                    start + process.stdout.read(4000)))
            self.process = process
            self.send(bridge.CONTROL, json.dumps(request).encode())
            if self.state == STOPPING:
                self.control(kill=True)
            while header := process.stdout.read(bridge.HEADER.size):
                channel, size = bridge.HEADER.unpack(header)
                data = process.stdout.read(size)
                if channel >= bridge.SCREEN:
                    self.screens[channel - bridge.SCREEN].feed(data)
                else:
                    self._received.emit(channel, data)
        except machines.SetupError as problem:
            error = str(problem)
        except Exception as problem:    # Shown to the user as the reason
            error = f"{type(problem).__name__}: {problem}"
        finally:
            self.process = None
            if process:
                try:
                    process.stdin.close()
                except OSError:
                    pass
                process.stdout.close()
                process.wait()
        self._finished.emit(error)

    @staticmethod
    def wsl_error(output):
        encoding = "utf-16-le" if b"\0" in output else "utf-8"
        text = output.decode(encoding, "replace").strip()
        return "The emulator's helper did not start.\n" + (
            text or ("" if engine.INSTALLED else "Is WSL installed?"))

    def finish(self, error):
        self.awake.stop()
        self.listener.stop()
        self.full_start.stop()
        self.killer.stop()
        if self.partial:
            self.append_log("\n")
        if not error and self.state != STOPPING and not self.error:
            text = self.messages.decode("utf-8", "replace").strip()
            # Graphics drivers write there too
            own = [line.split(": ", 1)[1] for line in text.splitlines()
                   if re.match(r"qemu-system-arm(\.exe)?: ", line)]
            text = "\n".join(own) or text
            if text or self.state == STARTING:
                error = text or "QEMU ended without a message"
        self.error = self.error or error
        self.task = ""
        self.jobs.clear()
        self.agent.reset()
        if self.capture and self.qmp_ready:
            self.note.emit(f"Saved {os.path.basename(self.capture)}")
            self.capture = ""
        self.qmp_ready = False
        self.debugger.ended()
        if self.with_patches:
            for name in ("nk", "qspi-patched"):
                try:
                    self.library.cache(self.machine, name).unlink(True)
                except OSError:
                    pass        # The next start replaces it
        self.with_patches, self.patched = False, []
        failed = self.error and self.state != STOPPING
        self.state = FAILED if failed else OFF
        self.changed.emit()

    def stop(self):
        """Lets the IHU save its data first if it can. The next call, or
        SHUT_DOWN_SECONDS, cut its power"""
        if not self.active or self.state == STOPPING and not self.shutting_down:
            return
        if self.task and not self.stop_after:
            self.stop_after = True      # Do not leave half a snapshot
            return
        if self.can_shut_down and not self.shutting_down and \
                not self.task and \
                not self.read_only:
            if self.state == PAUSED:
                self.execute("cont")
            self.shutting_down = True
            self.execute("system_powerdown")
            self.killer.start(SHUT_DOWN_SECONDS * 1000)
            self.set_state(STOPPING)
            return
        self.shutting_down = False
        if self.qmp_ready:
            self.execute("quit")
        elif self.process:
            self.control(kill=True)
        self.killer.start(4000)
        self.state = STOPPING
        self.changed.emit()

    def kill(self):
        if self.shutting_down:
            self.note.emit(f"{self.machine.name} took too long to shut down "
                           "and was switched off")
            self.stop()
        else:
            self.control(kill=True)

    # Messages

    def send(self, channel, data):
        process = self.process
        if not process:
            return
        try:
            with self.lock:
                process.stdin.write(bridge.HEADER.pack(channel, len(data)) +
                                    data)
                process.stdin.flush()
        except (OSError, ValueError):
            pass                # It is ending: the reading thread sees it too

    def control(self, **message):
        self.send(bridge.CONTROL, json.dumps(message).encode())

    def receive(self, channel, data):
        if channel == bridge.SERIAL:
            self.append_log(self.decoder.decode(data))
        elif channel == bridge.AGENT:
            self.agent.feed(data)
        elif channel == bridge.MESSAGES:
            self.messages = (self.messages + data)[-8000:]
            self.append_log(data.decode("utf-8", "replace"))
        elif channel == bridge.QMP:
            *lines, self.qmp_buffer = (self.qmp_buffer + data).split(b"\n")
            for line in lines:
                if line.strip():
                    self.receive_qmp(json.loads(line))
        elif channel == bridge.CONTROL:
            message = json.loads(data)
            if "id" in message:
                self.replies.pop(message["id"], lambda _: None)(message)
            elif "failed" in message:
                self.error = message["failed"]
            elif "note" in message:
                self.note.emit(message["note"])
            elif "command" in message:
                self.command = message["command"]
            elif "hardware_log" in message:
                path = message["hardware_log"]
                if message.get("distribution"):
                    path = (rf"\\wsl$\{message['distribution']}" +
                            path.replace("/", "\\"))
                self.hardware_log = path

    def append_log(self, text):
        before = self.partial
        *lines, last = LINE_END.split(before + text.replace("\0", ""))
        self.partial = last.lstrip("\r")
        self.log.extend(lines)
        for line in lines:
            self.agent.watch(line)
            if FULL_START_MARK in line:
                self.full_start.stop()
            if self.shut_down_mark and self.shut_down_mark in line:
                self.can_shut_down = True
        if lines:
            self.logged.emit("\n".join(lines))
        if self.partial != before:
            self.unfinished.emit()

    def type_serial(self, text):
        self.send(bridge.SERIAL, text.encode("ascii", "replace"))

    def add_line(self, line):
        """A line of our own, which must not end up in the middle of another"""
        self.log.append(line)
        self.logged.emit(line)

    # QMP

    def execute(self, command, reply=None, **arguments):
        """reply(result, error) is called with the answer"""
        name = next(self.ids)
        if reply:
            self.replies[name] = lambda m: reply(
                m.get("return"), m.get("error", {}).get("desc"))
        self.send(bridge.QMP, json.dumps({
            "execute": command, "id": name,
            "arguments": arguments}).encode() + b"\n")

    def monitor(self, line, reply, core=None):
        """One of QEMU's text commands. reply(text, error) is called"""
        self.execute("human-monitor-command", reply, **{
            "command-line": line,
            **({} if core is None else {"cpu-index": core})})

    def receive_qmp(self, message):
        event = message.get("event")
        if "QMP" in message:
            self.execute("qmp_capabilities")
            self.execute("query-status", self.connected)
        elif event == "STOP":
            if not self.debugger.machine_stopped():
                self.machine_paused()
        elif event == "RESUME":
            if not self.debugger.machine_resumed() and \
                    self.state != STOPPING and not self.task:
                self.set_state(RUNNING)
        elif event == "JOB_STATUS_CHANGE":
            if message["data"]["status"] == "concluded" and \
                    message["data"]["id"] in self.jobs:
                self.execute("query-jobs", self.job_ended)
        elif event == "RESET":
            self.agent.reset()
            self.debugger.restarted()
            self.started_at = time.monotonic()
            self.begin_full_start()
            self.changed.emit()
        elif event == "DEVICE_DELETED":
            if self.usb.pop(message["data"].get("device"), None):
                self.changed.emit()
        elif "id" in message:
            self.replies.pop(message["id"], lambda _: None)(message)

    def connected(self, status, error):
        self.qmp_ready = True
        self.awake.start()
        if self.subcpu_board:
            self.listener.start()
        self.debugger.connected()
        if self.capture:
            self.begin_capture()
        self.send_car()
        if self.snapshot and self.state != STOPPING:
            self.load_snapshot(self.snapshot)
        elif self.state != STOPPING:
            self.begin_full_start()
            self.set_state(RUNNING if status and status["running"] else PAUSED)

    def begin_full_start(self):
        """Without it, the bootloader restores the memory of an earlier start,
        with the drivers of that time"""
        if self.machine.full_start or self.with_patches:
            self.full_start_until = time.monotonic() + FULL_START_SECONDS
            self.full_start.start()

    def ask_full_start(self):
        # It only listens for a moment, so keep asking
        if self.state == PAUSED:
            self.full_start_until = time.monotonic() + FULL_START_SECONDS
        elif time.monotonic() > self.full_start_until:
            self.full_start.stop()
        else:
            self.send(bridge.SERIAL, FULL_START)

    def toggle_pause(self):
        if self.task:
            return
        if not self.debugger.available:
            self.execute("cont" if self.state == PAUSED else "stop")
        elif self.state == PAUSED:
            self.debugger.go_on()
        else:
            self.debugger.pause()

    def machine_paused(self):
        if self.state != STOPPING and not self.task:
            self.set_state(PAUSED)

    def save_machine(self):
        try:
            self.library.save(self.machine)
        except OSError as error:
            self.note.emit(f"Not saved: {error.strerror}")

    def reset(self):
        self.execute("system_reset")
        self.can_shut_down = False
        if self.state == PAUSED:
            self.execute("cont")

    def press(self, key, down):
        """A button of the IHU, which is a key for QEMU"""
        self.execute("input-send-event", events=[{"type": "key", "data": {
            "down": down, "key": {"type": "qcode", "data": key}}}])

    # The debug board. QEMU has it as an object that can always be changed

    @property
    def debug_board(self):
        """Its description, or None if this model has none"""
        return self.library.boards.get(self.machine.board, {}).get(
            "debug_board")

    def debug_arguments(self):
        board = self.debug_board
        if not board or not self.machine.debug_board:
            return []
        values = {"connected": "on", "switches": self.debug_switches,
                  "force-button": "on" if self.debug_button else "off"}
        return [part for name, value in values.items()
                for part in ("-global", f"{board['device']}.{name}={value}")]

    def set_debug(self, name, value):
        if self.qmp_ready and self.state in (RUNNING, PAUSED):
            self.execute("qom-set", self.debug_changed,
                         path=self.debug_board["path"], property=name,
                         value=value)

    def debug_changed(self, _, error):
        if error:
            self.note.emit("This QEMU build has no debug board yet. Run "
                           "scripts/build.sh and start the IHU again")

    def connect_debug_board(self, on):
        self.machine.debug_board = on
        self.debug_found = False
        try:
            self.library.save(self.machine)
        except OSError as error:
            self.note.emit(f"Not saved: {error.strerror}")
        if on:
            self.set_debug_inputs(self.debug_switches, self.debug_button)
        self.set_debug("connected", on)

    def set_debug_inputs(self, switches, button):
        self.debug_switches, self.debug_button = switches, button
        self.set_debug("switches", switches)
        self.set_debug("force-button", button)

    def ask_debug_board(self, reply):
        """reply(segments) is called with what the display shows"""
        def found(value, error):
            self.debug_found = bool(value)

        path = self.debug_board["path"]
        self.execute("qom-get", found, path=path, property="found")
        self.execute("qom-get", lambda value, error: reply(value or 0),
                     path=path, property="segments")

    # The car. QEMU has it as an object, too

    @property
    def car_board(self):
        """Its description, or None if this model has none"""
        return self.library.boards.get(self.machine.board, {}).get("car")

    def set_car(self, name, value):
        """name is one of CAR"""
        self.car[name] = value
        if self.qmp_ready and self.car_board and not self.car_missing and \
                self.state in (STARTING, RUNNING, PAUSED):
            self.execute("qom-set", self.car_changed,
                         path=self.car_board["path"], property=name,
                         value=value)

    def send_car(self):
        """A new QEMU knows nothing of what was set before"""
        for name, value in self.car.items():
            if value != CAR[name]:
                self.set_car(name, value)

    def car_changed(self, _, error):
        if error and not self.car_missing:
            self.car_missing = True
            self.note.emit("This QEMU build has no car yet. Run "
                           "scripts/build.sh and start the IHU again")
            self.changed.emit()

    # The sub-CPU. QEMU keeps its messages until they are read here

    @property
    def subcpu_board(self):
        """Its description, or None if this model has none"""
        return self.library.boards.get(self.machine.board, {}).get("subcpu")

    def listen(self):
        self.execute("qom-get", self.heard, path=self.subcpu_board["path"],
                     property="traffic")

    def heard(self, text, error):
        if error:
            self.listener.stop()
            self.traffic_missing = True
            self.changed.emit()
            return
        found = []
        for line in text.splitlines():
            if line.startswith("lost "):
                self.note.emit(f"{line[5:]} sub-CPU messages were lost")
            elif message := messages.parse_line(line, 1000):
                found.append(message)
        if found:
            self.traffic.extend(found)
            self.talked.emit(found)

    def send_message(self, text, reply):
        """text is in hexadecimal. reply(_, error) is called"""
        self.execute("qom-set", reply, path=self.car_board["path"],
                     property="message", value=text)

    # Internet traffic, as a file for Wireshark

    @property
    def internet(self):
        """Whether this IHU has a way to the internet, or None if the model
        never has"""
        board = self.board.get("internet")
        if not board:
            return None
        option = next(o for o in self.board["options"]
                      if o["id"] == board["option"])
        return self.machine.options.get(
            option["id"], option.get("default")) != board["off"]

    def record(self, path):
        """Now, or from the next start on. An empty path ends it"""
        if self.capture and self.qmp_ready:
            self.execute("object-del", id=CAPTURE)
        old, self.capture = self.capture, path
        if path and self.qmp_ready:
            self.begin_capture()
        elif old and not path and self.active:
            self.note.emit(f"Saved {os.path.basename(old)}")
        self.changed.emit()

    def begin_capture(self):
        def add(message):
            if "error" in message:
                added(None, message["error"])
            elif self.capture:
                self.execute("object-add", added, **{
                    "qom-type": "filter-dump", "id": CAPTURE,
                    "netdev": self.board["internet"]["netdev"],
                    "file": message["path"]})

        def added(_, error):
            if error:
                self.capture = ""
                self.note.emit(f"The traffic is not recorded: {error}")
                self.changed.emit()

        try:
            open(self.capture, "wb").close()    # The bridge wants it to exist
        except OSError as error:
            added(None, error.strerror)
            return
        name = next(self.ids)
        self.replies[name] = add
        self.control(id=name, path=self.capture)

    # Snapshots. They are in the files with the changes of all disks

    def snapshot_obstacle(self):
        """Why there can be none now, or an empty text"""
        if self.read_only:
            return "Snapshots need disks that are not read-only"
        if self.task:
            return self.task
        if self.state in (OFF, FAILED):
            return ""
        if self.state not in (RUNNING, PAUSED):
            return "Wait until it has started or stopped"
        if self.usb or self.usb_busy:
            return "Unplug the USB device first"
        if self.agent.busy:
            return f"Still busy: {self.agent.busy}"
        return ""

    def setup(self):
        """What has to be the same when a snapshot is loaded"""
        return [self.machine.board, bool(self.machine.agent),
                {o["id"]: self.machine.options.get(o["id"], o.get("default"))
                 for o in self.board["options"]}]

    def snapshot_mismatch(self, entry):
        made = entry["details"].get("setup")
        now = self.setup()
        if made:
            # Options that came with a later Coconut do not matter
            now[2] = {i: v for i, v in now[2].items() if i in made[2]}
        if made and made != now:
            return ("The IHU's setup has changed since this snapshot. "
                    "Restore the model, processor cores and helper setting "
                    "first.")
        return ""

    def begin(self, task, command, name, done):
        """Stop the IHU and work on a snapshot. done(error) comes next"""
        def stopped(_, error):
            if error:
                done(error)
            else:
                self.execute("query-block", found)

        def found(blocks, error):
            nodes = [b["inserted"]["node-name"] for b in blocks or ()
                     if b.get("inserted", {}).get("drv") == "qcow2"
                     and not b["inserted"]["ro"]]
            if error or not nodes:
                done(error or "there is no disk to keep it on")
                return
            job = f"snapshot{next(self.ids)}"
            self.jobs[job] = done
            arguments = {"job-id": job, "tag": name, "devices": nodes}
            if command != "snapshot-delete":
                arguments["vmstate"] = nodes[0]
            self.execute(command, lambda _, error: error and
                         self.jobs.pop(job)(error), **arguments)

        self.task = task
        self.changed.emit()
        self.execute("stop", stopped)

    def job_ended(self, jobs, _):
        for job in jobs or ():
            if job["status"] == "concluded" and job["id"] in self.jobs:
                self.execute("job-dismiss", id=job["id"])
                self.jobs.pop(job["id"])(job.get("error"))

    def end_task(self, go_on):
        self.task = ""
        if go_on:
            self.execute("cont")
        self.changed.emit()
        if self.stop_after:
            self.stop_after = False
            self.stop()

    def save_snapshot(self, name, done=lambda: None):
        go_on = self.state == RUNNING

        def saved(error):
            if error:
                end(f"The snapshot was not saved: {error}")
                return
            # While it stands still, so that it fits
            request = next(self.ids)
            self.replies[request] = lambda message: end(
                message.get("error") or f"Snapshot “{name}” is saved")
            self.control(id=request, keep=name, details={
                "setup": self.setup(), "agent": self.agent.state(),
                "can_shut_down": self.can_shut_down,
                "seconds": time.monotonic() - self.started_at})

        def end(message):
            self.add_line(f"[Coconut] {message}")
            self.note.emit(message)
            self.end_task(go_on)
            done()

        self.begin("Saving a snapshot", "snapshot-save", name, saved)

    def delete_snapshot(self, name, done=lambda: None):
        go_on = self.state == RUNNING

        def deleted(error):
            if error:
                self.note.emit(f"The snapshot was not deleted: {error}")
            self.end_task(go_on)
            done()

        self.begin("Deleting a snapshot", "snapshot-delete", name, deleted)

    def load_snapshot(self, entry):
        """entry is from the list of the bridge. Starts the machine if needed"""
        if not self.active:
            self.start(entry)
            return
        self.snapshot = None

        def loaded(error):
            if error:
                # It can be half loaded, so it cannot go on
                self.error = f"The snapshot could not be loaded: {error}"
                self.task = ""
                self.execute("quit")
                self.killer.start(4000)
                return
            details = entry["details"]
            self.debugger.restarted()
            self.agent.restore(details.get("agent", {}))
            self.android_auto.begin()
            self.can_shut_down = details.get("can_shut_down", False)
            self.started_at = time.monotonic() - details.get("seconds", 0)
            self.add_line(f"[Coconut] Snapshot “{entry['name']}” is loaded")
            self.end_task(True)

        self.begin("Loading a snapshot", "snapshot-load", entry["name"],
                   loaded)

    # USB

    def is_dump(self, path, info):
        """Dumps must stay as they are, also when chosen by mistake"""
        used = (part for m in self.library.machines
                for slot in m.storage.values()
                for part in (slot.get("path"),
                             *slot.get("partitions", {}).values()) if part)
        for other in used:
            try:
                if os.path.samefile(path, other):
                    return True
            except OSError:
                pass        # that one is missing
        return images.is_dump(info)

    def insert_usb(self, path, read_only=False):
        """Plug in a disk image, which the IHU can write to"""
        if self.usb or self.usb_busy:
            self.note.emit("There is only one USB port. Unplug the other "
                           "device first")
            return
        try:
            info = images.identify(path)
        except images.ImageError as error:
            self.note.emit(f"Not plugged in: {error}")
            return
        title = os.path.basename(path)
        locked = not read_only and self.is_dump(path, info)
        read_only = read_only or locked
        stick = f"usb{next(self.ids)}"

        def add(message):
            if "error" in message:
                failed(message["error"])
                return
            file = message["path"].replace(",", ",,").replace("\\", "\\\\")
            file = file.replace('"', '\\"')
            self.execute("human-monitor-command", added, **{
                "command-line": f'drive_add 0 "if=none,id={stick}-disk,'
                f'format={info.format if info else "raw"},file={file},'
                f'readonly={"on" if read_only else "off"}"'})

        def added(result, error):
            problem = error or (result or "").strip()
            if problem != "OK":
                failed(problem)
                return
            self.execute(
                "device_add", plugged, driver="usb-storage", id=stick,
                drive=f"{stick}-disk", removable=True, **self.board["usb"])

        def plugged(_, error):
            if error:
                # Or the file would stay open
                self.execute("human-monitor-command", **{
                    "command-line": f"drive_del {stick}-disk"})
                failed(error)
                return
            self.usb_busy = False
            self.usb[stick] = title + (" (read-only)" if read_only else "")
            self.note.emit(
                f"{title} is plugged in" +
                (", read-only because it is a dump of an IHU" if locked else
                 ", read-only" if read_only else ""))
            self.changed.emit()

        def failed(problem):
            self.usb_busy = False
            self.note.emit(f"The USB stick was not accepted: {problem}")

        self.usb_busy = True
        name = next(self.ids)
        self.replies[name] = add
        self.control(id=name, path=path)

    def list_usb(self, reply):
        """reply(devices of this computer) is called"""
        def listed(text, _):
            devices = usb.parse((text or "").replace("\r", ""))
            if engine.native(self.library.settings):
                devices = usb.on_windows(devices)
            reply(devices)

        self.monitor("info usbhost", listed)

    def insert_usb_device(self, device):
        """Hand over a device of this computer"""
        if self.usb or self.usb_busy:
            self.note.emit("There is only one USB port. Unplug the other "
                           "device first")
            return
        name = f"usb{next(self.ids)}"

        def plugged(_, error):
            if error:
                failed(error)
                return
            # It is accepted even if it could not be opened
            self.execute("qom-get", checked, property="attached",
                         path=f"/machine/peripheral/{name}")

        def checked(attached, error):
            if not attached:
                self.execute("device_del", id=name)
                failed(error or "another program is using it")
                return
            self.usb_busy = False
            self.usb[name] = device.title
            self.note.emit(f"{device.title} is plugged in")
            self.changed.emit()

        def failed(problem):
            self.usb_busy = False
            self.note.emit(f"{device.title} was not plugged in: {problem}")

        self.usb_busy = True
        way = {"usbdk": device.usbdk} \
            if engine.native(self.library.settings) else {}
        # By port, because phones become another device to connect to a car
        self.execute("device_add", plugged, driver="usb-host", id=name,
                     hostbus=device.bus, hostport=device.port, **way,
                     **self.board["usb"])

    def eject_usb(self, stick):
        self.execute("device_del", id=stick)

    # Screens

    def make_screen(self, index):
        screen = Rfb(lambda data: self.send(bridge.SCREEN + index, data),
                     lambda *_: self.screen_resized.emit(index),
                     lambda: self.screen_updated.emit(index))
        screen.watched = index in self.watched or \
            not self.board["screens"][index].get("messages")
        return screen

    def watch(self, index, wanted):
        """A screen with its own window needs a picture only while it is open"""
        (self.watched.add if wanted else self.watched.discard)(index)
        if index < len(self.screens):
            self.screens[index].watch(wanted)

    def keep_awake(self):
        now = time.monotonic()
        for screen in self.screens:
            screen.stay_awake(now)
