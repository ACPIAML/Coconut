"""Runs next to QEMU and carries its sockets over stdin and stdout.

A child process of the window, or one inside WSL. The window looks the same to
both, and QEMU ends when the window does. Only the standard library is used, as
this can run with the system's Python.

Frames in both directions: u8 channel, u32 length (little-endian), data. The
first frame to the bridge is the start request, see Bridge.command_line().
"""
import ctypes
import hashlib
import json
import mmap
import os
import selectors
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time

MAGIC = b"COCONUT1"
CONTROL, QMP, SERIAL, MESSAGES, AGENT, SCREEN = 0, 1, 2, 3, 4, 16
HEADER = struct.Struct("<BI")
SECTOR = 512
CHUNK = 1 << 18
# What the IHUs have written, by machine. In Linux, as Windows' files are slow
CHANGES = "~/.local/share/coconut/changes"
SMALL = 16 << 20                # files that are compared by their contents
WINDOWS = sys.platform == "win32"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
if WINDOWS:
    CHANGES = os.path.join(os.environ.get("COCONUT_HOME") or os.path.join(
        os.environ["LOCALAPPDATA"], "Coconut"), "changes")


class StartError(Exception):
    pass


def local_path(path):
    """The path of a file here, which may be given as a Windows path"""
    if not WINDOWS and ("\\" in path or path[1:2] == ":"):
        done = subprocess.run(["wslpath", "-u", path], capture_output=True,
                              text=True)
        if done.returncode:
            raise StartError(f"WSL cannot reach {path}")
        path = done.stdout.rstrip("\n")
    if not os.path.exists(path):
        raise StartError(f"{path} does not exist" +
                         ("" if WINDOWS else ", or WSL cannot reach it"))
    return path


def quote(value):
    return value.replace(",", ",,")


def changes_folder(name):
    if not name or "/" in name or "\\" in name or name.startswith("."):
        raise StartError(f"Not a name for saved changes: {name}")
    return os.path.join(os.path.expanduser(CHANGES), name)


def fingerprint(parts):
    """Tells whether a disk is still the same: (path, offset, bytes) of all its
    pieces. Large files are not read, only their size and time are used."""
    result = hashlib.sha256()
    for path, offset, size in parts:
        result.update(f"{offset} {size} ".encode())
        if not path:
            continue
        status = os.stat(path)
        if status.st_size <= SMALL:
            with open(path, "rb") as f:
                result.update(f.read())
        else:
            result.update(f"{status.st_size} {status.st_mtime_ns} ".encode())
    return result.hexdigest()[:12]


def disk_size(path, kind):
    if kind == "qcow2":
        with open(path, "rb") as f:
            return struct.unpack_from(">Q", f.read(32), 24)[0]
    return os.path.getsize(path)


def make_layer(path, size):
    """An empty qcow2 file. What is not in it is read from the disk below,
    which QEMU gets on its command line as that can be a temporary file."""
    cluster = 1 << 16
    tables = -(-size // (cluster * cluster // 8))
    clusters = 3 + -(-tables * 8 // cluster)
    header = struct.pack(
        ">4sIQIIQIIQQIIQQQQII", b"QFI\xfb", 3, 0, 0, 16, size, 0, tables,
        3 * cluster, cluster, 1, 0, 0, 0, 0, 0, 4, 104)
    with open(path + ".new", "wb") as f:
        f.write(header)
        f.seek(cluster)
        f.write(struct.pack(">Q", 2 * cluster))
        f.seek(2 * cluster)
        f.write(struct.pack(">H", 1) * clusters)
        f.truncate(clusters * cluster)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + ".new", path)


def snapshot_table(path):
    """Return {name: (time, bytes)} of the snapshots in a qcow2 file"""
    result = {}
    with open(path, "rb") as f:
        count, offset = struct.unpack_from(">IQ", f.read(72), 60)
        f.seek(offset)
        for _ in range(count):
            (_, _, id_size, name_size, seconds, _, _, size,
             extra_size) = struct.unpack(">QIHHIIQII", f.read(40))
            extra = f.read(extra_size)
            if len(extra) >= 8:
                size, = struct.unpack_from(">Q", extra)
            f.seek(id_size, os.SEEK_CUR)
            name = f.read(name_size).decode("utf-8", "replace")
            result[name] = (seconds, size)
            f.seek(-f.tell() % 8, os.SEEK_CUR)
    return result


def current_layers(folder):
    """The file of each disk that was used last. Those of other dumps stay"""
    newest = {}
    for name in os.listdir(folder) if os.path.isdir(folder) else ():
        if name.endswith(".qcow2"):
            path = f"{folder}/{name}"
            drive = name.rpartition("-")[0]
            if drive not in newest or os.stat(path).st_mtime_ns > \
                    os.stat(newest[drive]).st_mtime_ns:
                newest[drive] = path
    return list(newest.values())


def snapshot_details(folder):
    """What the window wants to know when it loads them"""
    try:
        with open(f"{folder}/snapshots.json", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def keep_details(folder, name, details):
    known = snapshot_details(folder)
    known[name] = details
    path = f"{folder}/snapshots.json"
    with open(path + ".new", "w", encoding="utf-8") as f:
        json.dump(known, f)
    os.replace(path + ".new", path)


def list_snapshots(folder):
    """Those that all disks have, the newest first"""
    tables = [snapshot_table(p) for p in current_layers(folder)]
    details = snapshot_details(folder)
    names = set.intersection(*map(set, tables)) if tables else ()
    return sorted(({"name": name,
                    "time": max(t[name][0] for t in tables),
                    # Only one of the files has the contents of the memory
                    "size": max(t[name][1] for t in tables),
                    "details": details.get(name, {})} for name in names),
                  key=lambda s: (-s["time"], s["name"]))


def delete_snapshot(folder, name):
    """While the machine is off"""
    for path in current_layers(folder):
        if name not in snapshot_table(path):
            continue
        try:
            done = subprocess.run(["qemu-img", "snapshot", "-d", name, path],
                                  capture_output=True, text=True,
                                  creationflags=NO_WINDOW)
        except FileNotFoundError as error:
            raise StartError("qemu-img is missing. Run "
                             "scripts/install-deps.sh again") from error
        if done.returncode:
            raise StartError(done.stderr.strip())


def mentions(path, word):
    with open(path, "rb") as f, \
            mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        return data.find(word) >= 0


def graphics_environment(choice):
    """What draws the guest's OpenGL. Same rule as in scripts/run.sh"""
    if WINDOWS:
        return {"COCONUT_WARP": "1"} if choice == "software" else {}
    wsl = "/usr/lib/wsl/lib"
    if choice == "auto":
        if not os.path.exists("/proc/sys/fs/binfmt_misc/WSLInterop") and \
                not os.path.exists("/dev/dxg"):
            return {}           # not WSL: the system's own driver
        present = os.path.exists("/dev/dxg") and \
            os.path.exists(f"{wsl}/libd3d12.so")
        choice = "host" if present else "software"
    if choice == "software":
        return {"GALLIUM_DRIVER": "llvmpipe"}
    env = {}
    if os.path.exists("/dev/dxg"):
        env["GALLIUM_DRIVER"] = os.environ.get("GALLIUM_DRIVER", "d3d12")
        old = os.environ.get("LD_LIBRARY_PATH")
        env["LD_LIBRARY_PATH"] = wsl + (f":{old}" if old else "")
    return env


def sound_server():
    """The address of a PulseAudio server, or None"""
    found = os.environ.get("PULSE_SERVER")
    if found:
        return found
    for path in ("/mnt/wslg/PulseServer",
                 f"/run/user/{os.getuid()}/pulse/native"):
        if os.path.exists(path):
            return f"unix:{path}"
    return None


def make_sparse(file):
    """Windows only leaves out what was not written if it is told to"""
    if WINDOWS:
        import msvcrt
        ctypes.windll.kernel32.DeviceIoControl(     # FSCTL_SET_SPARSE
            ctypes.c_void_p(msvcrt.get_osfhandle(file.fileno())), 0x900C4,
            None, 0, None, 0, ctypes.byref(ctypes.c_ulong()), None)


def end_with_us(process):
    """Windows ends the process when this one is gone, however that happens"""
    kernel = ctypes.windll.kernel32
    kernel.CreateJobObjectW.restype = ctypes.c_void_p
    job = ctypes.c_void_p(kernel.CreateJobObjectW(None, None))
    limits = ctypes.create_string_buffer(144)   # EXTENDED_LIMIT_INFORMATION
    struct.pack_into("<I", limits, 16, 0x2000)  # KILL_ON_JOB_CLOSE
    # The handle is left open on purpose
    if not kernel.SetInformationJobObject(job, 9, limits, len(limits)) or \
            not kernel.AssignProcessToJobObject(
                job, ctypes.c_void_p(int(process._handle))):
        raise StartError("Windows did not let QEMU run together with Coconut")


def as_socket(read):
    """Windows can wait for sockets only, not for pipes"""
    ours, theirs = socket.socketpair()

    def carry():
        try:
            while data := read(CHUNK):
                theirs.sendall(data)
        except OSError:
            pass
        theirs.close()
    threading.Thread(target=carry, daemon=True).start()
    return ours


class Bridge:
    def __init__(self, request, folder):
        self.request, self.folder = request, folder
        self.selector = selectors.DefaultSelector()
        self.channels = {}
        self.ports = {}
        self.process = None

    def send(self, channel, data):
        view = memoryview(HEADER.pack(channel, len(data)) + data)
        while view:
            view = view[os.write(1, view):]

    def tell(self, **message):
        self.send(CONTROL, json.dumps(message).encode())

    def drive_file(self, drive):
        """Return the file of a drive, and the formats it is in: the first is
        inside the second.

        A disk made of several pieces becomes a small VMDK file that refers to
        them, so that nothing has to be copied.
        """
        if "extents" not in drive:
            return local_path(drive["path"]), [drive["format"]]
        lines = ["# Disk DescriptorFile", "version=1", "CID=fffffffe",
                 # No empty line: QEMU would then use the first piece twice
                 "parentCID=ffffffff", 'createType="twoGbMaxExtentFlat"']
        for extent in drive["extents"]:
            if extent["path"]:
                path = local_path(extent["path"])
                if '"' in path or len(path.encode()) > 500:
                    raise StartError(f"Move or rename this file: {path}")
            else:
                # QEMU ignores pieces of the type ZERO
                path = f'{self.folder}/{drive["name"]}-{len(lines)}.zero'
                with open(path, "wb") as f:
                    make_sparse(f)
                    f.truncate(extent["bytes"])
            lines.append(f'RW {extent["bytes"] // SECTOR} FLAT "{path}" '
                         f'{extent["offset"] // SECTOR}')
        lines += ['ddb.adapterType = "ide"', ""]
        name = f'{self.folder}/{drive["name"]}.vmdk'
        with open(name, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        inside = drive.get("format", "raw")
        return name, ["vmdk"] if inside == "raw" else [inside, "vmdk"]

    def drive_option(self, drive):
        """The dumps are only read. What the IHU writes goes to a file of its
        own, which is kept, or for read-only disks to one that QEMU deletes."""
        path, kinds = self.drive_file(drive)
        option = f'if={drive["interface"]},'
        plain = f"{option}format={kinds[0]},file={quote(path)},snapshot=on"
        below = [f"{'file.' * i}driver={kind}"
                 for i, kind in enumerate([*kinds, "file"])]
        below.append(f"{'file.' * len(kinds)}filename={quote(path)}")
        if len(kinds) > 1:
            plain = ",".join([f"{option}format={kinds[0]}", *below[1:],
                              "snapshot=on"])
        name = self.request.get("changes")
        if not name:
            return plain
        folder = changes_folder(name)
        # Changes only make sense on top of the disk they were made to. That
        # is another one if files of Windows CE are replaced for one start
        original = drive.get("original", drive)
        if "extents" in original:
            pieces = [(e["path"] and local_path(e["path"]), e["offset"],
                       e["bytes"]) for e in original["extents"]]
            size = sum(e["bytes"] for e in original["extents"])
            if original.get("format", "raw") != "raw":
                size = disk_size(pieces[0][0], original["format"])
        else:
            file = local_path(original["path"])
            size = disk_size(file, original["format"])
            pieces = [(file, 0, size)]
        layer = f'{folder}/{drive["name"]}-{fingerprint(pieces)}.qcow2'
        read_only = self.request.get("read_only")
        if not os.path.exists(layer):
            if os.path.isdir(folder) and any(
                    f.startswith(drive["name"] + "-")
                    and f.endswith(".qcow2") for f in os.listdir(folder)):
                self.tell(note=f"The dump for “{drive['name']}” was "
                               "replaced, so changes saved for the old one "
                               "are not used")
            if read_only:
                return plain
            os.makedirs(folder, exist_ok=True)
            make_layer(layer, size)
        return (f"{option}format=qcow2,file={quote(layer)}" +
                "".join(f",backing.{part}" for part in below) +
                (",snapshot=on" if read_only else ""))

    def binary(self):
        build = os.path.expanduser(self.request.get("build") or
                                   "~/.cache/coconut/build")
        return f"{build}/qemu-system-arm" + (".exe" if WINDOWS else "")

    def command_line(self):
        r = self.request
        binary = self.binary()
        if not os.access(binary, os.X_OK):
            raise StartError(f"QEMU is missing: there is no {binary}.\n" + (
                "Install Coconut again, or run scripts/build-windows.sh."
                if WINDOWS else "Run scripts/build.sh first."))
        # The screens want a keyboard layout, and the IHU has no keyboard
        os.mkdir(f"{self.folder}/keymaps")
        with open(f"{self.folder}/keymaps/en-us", "w", encoding="utf-8") as f:
            f.write("# Empty\n")
        if r.get("agent") and not mentions(binary, b"agent-program"):
            r["agent"] = ""
            self.tell(note="This QEMU build cannot run programs in Windows CE "
                      "yet. Run scripts/build.sh again")
        machine = r["machine"]
        if r.get("agent"):
            machine += ",agent=agent,agent-program=" + \
                quote(local_path(r["agent"]))
        args = [binary, "-L", self.folder, "-M", machine,
                "-name", quote(r["name"]),
                "-display", "none", "-monitor", "none",
                "-qmp", self.address("qmp"),
                "-serial", self.address("serial")]
        if r.get("agent"):
            args += ["-chardev", "socket,id=agent," + (
                "host=127.0.0.1,port=%d" % self.ports["agent"] if WINDOWS
                else f"path={self.folder}/agent")]
        env = {**os.environ, **graphics_environment(r.get("graphics", "auto"))}
        server = sound_server() if r.get("sound") and not WINDOWS else None
        if WINDOWS:
            pass
        elif server:
            env["PULSE_SERVER"] = server
        elif r.get("sound"):
            self.tell(note="No sound: PulseAudio was not found")
        args += ["-audio", ("dsound" if r.get("sound") else "none")
                 if WINDOWS else "pa" if server else "none"]
        for i, screen in enumerate(r["screens"]):
            option = self.address(f"screen{i}") + ",share=ignore"
            if WINDOWS:
                option = option.removeprefix("tcp:") + ",reverse=on"
            if screen.get("device"):
                option += f',display={screen["device"]}'
                option += f',head={screen.get("head", 0)}'
            args += ["-vnc", option]
        for drive in r["drives"]:
            args += ["-drive", self.drive_option(drive)]
        if r.get("hardware_log"):
            logs = os.path.join(os.path.dirname(CHANGES), "logs") if WINDOWS \
                else os.path.expanduser("~/.cache/coconut/logs")
            os.makedirs(logs, exist_ok=True)
            log = f'{logs}/{r["id"]}.log'
            args += ["-d", "unimp,guest_errors", "-D", log]
            self.tell(hardware_log=log, distribution=os.environ.get(
                "WSL_DISTRO_NAME"))
        if r.get("paused"):
            args.append("-S")
        env.update(r.get("env", {}))
        return args + r.get("args", []), env

    def address(self, name):
        """Where QEMU connects to, or for the screens in Linux, listens"""
        return f"tcp:127.0.0.1:{self.ports[name]}" if WINDOWS else \
            f"unix:{self.folder}/{name}"

    def listen(self, name):
        if WINDOWS:             # Python has no Unix sockets there
            s = socket.create_server(("127.0.0.1", 0))
            self.ports[name] = s.getsockname()[1]
            return s
        s = socket.socket(socket.AF_UNIX)
        s.bind(f"{self.folder}/{name}")
        s.listen(1)
        return s

    def start(self):
        binary = self.binary()
        self.request["screens"] = [
            s for s in self.request["screens"]
            if not s.get("needs") or not os.path.exists(binary) or
            mentions(binary, s["needs"].encode())]
        listeners = {QMP: self.listen("qmp"), SERIAL: self.listen("serial")}
        if self.request.get("agent"):
            listeners[AGENT] = self.listen("agent")
        if WINDOWS:
            for i in range(len(self.request["screens"])):
                listeners[SCREEN + i] = self.listen(f"screen{i}")
        args, env = self.command_line()
        if WINDOWS:
            options = {"creationflags": NO_WINDOW}
        else:
            libc = ctypes.CDLL(None)
            # PR_SET_PDEATHSIG: do not outlive the bridge
            options = {"preexec_fn": lambda: libc.prctl(1, signal.SIGKILL)}
        self.process = subprocess.Popen(
            args, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, cwd=self.folder, **options)
        if WINDOWS:
            end_with_us(self.process)
        self.tell(command=args, pid=self.process.pid)
        for channel, s in listeners.items():
            self.selector.register(s, selectors.EVENT_READ,
                                   ("accept", channel))
        output, orders = self.process.stdout, 0
        if WINDOWS:
            output = as_socket(output.read1)
            orders = as_socket(lambda size: os.read(0, size))
        self.selector.register(output, selectors.EVENT_READ,
                               ("read", MESSAGES))
        self.selector.register(orders, selectors.EVENT_READ, ("stdin", None))

    def open_screens(self):
        for i in range(len(self.request["screens"])):
            s = socket.socket(socket.AF_UNIX)
            # QEMU may not have come as far as opening it
            for attempt in range(500):
                try:
                    s.connect(f"{self.folder}/screen{i}")
                    break
                except OSError:
                    if self.process.poll() is not None:
                        return
                    time.sleep(0.02)
            else:
                raise StartError("QEMU did not open its screen")
            self.add(SCREEN + i, s)

    def add(self, channel, s):
        s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
        if WINDOWS:
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.channels[channel] = s
        self.selector.register(s, selectors.EVENT_READ, ("read", channel))

    def from_window(self, channel, data):
        if channel != CONTROL:
            if channel in self.channels:
                try:
                    self.channels[channel].sendall(data)
                except OSError:
                    pass        # QEMU is ending, which is reported elsewhere
            return
        message = json.loads(data)
        if message.get("kill"):
            self.process.kill()
        elif "keep" in message:
            try:
                keep_details(changes_folder(self.request["changes"]),
                             message["keep"], message["details"])
                self.tell(id=message["id"])
            except OSError as error:
                self.tell(id=message["id"], error=str(error))
        elif "path" in message:
            try:
                self.tell(id=message["id"], path=local_path(message["path"]))
            except StartError as error:
                self.tell(id=message["id"], error=str(error))

    def run(self):
        """Carry data until QEMU or the window ends"""
        pending = bytearray()
        while True:
            for key, _ in self.selector.select():
                action, channel = key.data
                if action == "accept":
                    connection, _ = key.fileobj.accept()
                    self.selector.unregister(key.fileobj)
                    key.fileobj.close()
                    self.add(channel, connection)
                    if channel != QMP or WINDOWS:
                        continue
                    self.open_screens()
                    continue
                try:
                    data = key.fileobj.recv(CHUNK) if WINDOWS else \
                        os.read(key.fd, CHUNK)
                except OSError:
                    data = b""
                if action == "stdin":
                    if not data:
                        return None
                    pending += data
                    while len(pending) >= HEADER.size:
                        target, size = HEADER.unpack_from(pending)
                        end = HEADER.size + size
                        if len(pending) < end:
                            break
                        self.from_window(target,
                                         bytes(pending[HEADER.size:end]))
                        del pending[:end]
                elif data:
                    self.send(channel, data)
                else:
                    self.selector.unregister(key.fileobj)
                    if channel == MESSAGES:
                        return self.process.wait()

    def stop(self):
        if self.process and self.process.poll() is None:
            if not WINDOWS:
                self.process.terminate()
            elif QMP in self.channels:
                # Windows has no signal that lets it close its disks
                try:
                    self.channels[QMP].sendall(b'{"execute": "quit"}\n')
                except OSError:
                    pass
            else:
                self.process.kill()
            try:
                self.process.wait(3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()


def read_exactly(size):
    data = b""
    while len(data) < size:
        more = os.read(0, size - len(data))
        if not more:
            sys.exit(1)
        data += more
    return data


def main():
    if WINDOWS:
        import msvcrt
        for stream in (0, 1):
            msvcrt.setmode(stream, os.O_BINARY)
    os.write(1, MAGIC)
    _, size = HEADER.unpack(read_exactly(HEADER.size))
    request = json.loads(read_exactly(size))
    if "discard" in request:
        shutil.rmtree(changes_folder(request["discard"]), ignore_errors=True)
        return
    folder = None
    if "snapshots" not in request and "delete" not in request:
        folder = tempfile.mkdtemp(prefix="coconut-")
    bridge = Bridge(request, folder)
    if not folder:
        try:
            if "delete" in request:
                delete_snapshot(changes_folder(request["changes"]),
                                request["delete"])
                bridge.tell()
            else:
                bridge.tell(snapshots=list_snapshots(
                    changes_folder(request["snapshots"])))
        except (StartError, OSError, ValueError, struct.error) as error:
            bridge.tell(failed=str(error))
        return
    try:
        bridge.start()
        code = bridge.run()
        if code is not None:
            bridge.tell(exit=code)
    except StartError as error:
        bridge.tell(failed=str(error))
    except BrokenPipeError:
        pass
    finally:
        bridge.stop()
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    main()
