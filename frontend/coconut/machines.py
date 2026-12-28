"""IHU models, and the machines that the user has set up from them.

A model is a file in boards/ next to this file, or in the boards folder of the
user's data. See boards/README.md. A machine is a model with the user's own
dumps and choices, saved as one file.
"""
from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import re
import sys
import zlib

from . import ROOT, images
from .engine import build_folder

sys.path.append(str(ROOT / "tools"))
import match_qspi  # noqa: E402  (found through the line above)

GRAPHICS = [("auto", "Automatic"), ("host", "Graphics card"),
            ("software", "Software, slower")]


# Marks of machines in the list
COLOURS = {"": "None", "#c2453a": "Red", "#cf7a1e": "Orange",
           "#b89a10": "Yellow", "#2f9563": "Green", "#2b8fa8": "Turquoise",
           "#3b6fd1": "Blue", "#8757c2": "Purple"}


class SetupError(Exception):
    """Something the user has to change before the machine can start"""


def data_folder():
    if os.environ.get("COCONUT_HOME"):
        return Path(os.environ["COCONUT_HOME"])
    if sys.platform == "win32":
        return Path(os.environ["LOCALAPPDATA"]) / "Coconut"
    return Path(os.environ.get("XDG_DATA_HOME",
                               Path.home() / ".local/share")) / "coconut"


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2, ensure_ascii=False),
                         encoding="utf-8")
    temporary.replace(path)


# Models

def load_boards():
    """Return the models by id, and messages about files that are wrong"""
    raw, boards, problems = {}, {}, []
    for folder in (Path(__file__).parent / "boards", data_folder() / "boards"):
        for path in sorted(folder.glob("*.json")):
            try:
                raw[path.stem] = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as error:
                problems.append(f"{path}: {error}")

    def resolve(name, seen=()):
        if name in seen or name not in raw:
            raise ValueError(f"based on {name}, which does not work")
        board = raw[name]
        if "based_on" in board:
            base = resolve(board["based_on"], (*seen, name))
            board = merge(base, board)
        return board

    for name in raw:
        try:
            board = {"screens": [], "storage": [], "options": [],
                     "description": "", **resolve(name), "id": name}
            for key in ("name", "machine"):
                if key not in board:
                    raise ValueError(f"{key} is missing")
            for slot in board["storage"]:
                for key in ("id", "name", "kind", "interface"):
                    if key not in slot:
                        raise ValueError(f"{key} of a storage entry is missing")
            boards[name] = board
        except (ValueError, TypeError, AttributeError) as error:
            problems.append(f"{name}: {error}")
    return boards, problems


def picture_path(name):
    """The file of a picture in a model's guide, or None"""
    for folder in (data_folder() / "boards", Path(__file__).parent / "boards"):
        path = folder / "pictures" / Path(name).name
        if name and path.is_file():
            return path
    return None


def storage_names():
    return {s["id"] for b in load_boards()[0].values() for s in b["storage"]}


def disk_folders(folder):
    """The folders in it that tools/make_hdd.py puts on a disk"""
    names = {p.name.upper() for p in Path(folder).iterdir() if p.is_dir()}
    return [n for n in ("HDD", *(f"HDD{i}" for i in range(1, 10)))
            if n in names]


def merge(base, changes):
    """Entries of storage and options with the same id are combined"""
    result = {**base, **changes}
    for key in ("storage", "options"):
        if key not in changes:
            continue
        entries = {e["id"]: e for e in base.get(key, [])}
        for entry in changes[key]:
            entries[entry["id"]] = {**entries.get(entry["id"], {}), **entry}
        result[key] = [e for e in entries.values() if not e.get("removed")]
    return result


def slot_accepts(slot, info):
    return info is not None and info.kind == slot["kind"]


# Machines

@dataclass
class Machine:
    id: str
    name: str
    board: str
    # Slot id: {"path": file, "partitions": {"2": file}}
    storage: dict = field(default_factory=dict)
    options: dict = field(default_factory=dict)
    graphics: str = "auto"
    sound: bool = True
    hardware_log: bool = True
    agent: bool = True
    read_only: bool = False     # forget what the IHU writes
    full_start: bool = False    # do not use the IHU's startup snapshot
    arguments: str = ""
    note: str = ""
    colour: str = ""
    debug_port: int = 0         # 0: off
    debug_wait: bool = False
    debug_board: bool = False   # connected
    watches: list = field(default_factory=list)     # see debugger.py

    def file(self, slot):
        return self.storage.get(slot, {}).get("path", "")


class Library:
    def __init__(self):
        self.folder = data_folder()
        self.boards, self.problems = load_boards()
        self.machines = []
        for path in sorted((self.folder / "machines").glob("*.json")):
            try:
                known = Machine.__dataclass_fields__
                values = json.loads(path.read_text(encoding="utf-8"))
                self.machines.append(Machine(**{
                    k: v for k, v in values.items() if k in known}))
            except (OSError, ValueError, TypeError, AttributeError) as error:
                self.problems.append(f"{path}: {error}")
        self.machines.sort(key=lambda m: images.natural(m.name))
        try:
            self.settings = json.loads((self.folder / "settings.json")
                                       .read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.settings = {}

    def new_id(self, name):
        base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "ihu"
        used = {m.id for m in self.machines}
        result, n = base, 2
        # Also not that of a file that could not be read
        while result in used or self.path(result).exists():
            result, n = f"{base}-{n}", n + 1
        return result

    def new_name(self, base):
        used = {m.name.casefold() for m in self.machines}
        result, n = base, 2
        while result.casefold() in used:
            result, n = f"{base} {n}", n + 1
        return result

    def path(self, name):
        return self.folder / "machines" / f"{name}.json"

    def save(self, machine):
        write_json(self.path(machine.id), asdict(machine))
        if machine not in self.machines:
            self.machines = [m for m in self.machines if m.id != machine.id]
            self.machines.append(machine)
        self.machines.sort(key=lambda m: images.natural(m.name))

    def remove(self, machine):
        self.path(machine.id).unlink(missing_ok=True)
        self.cache(machine).unlink(missing_ok=True)
        self.machines.remove(machine)

    def cache(self, machine):
        return self.folder / "cache" / f"{machine.id}-qspi.bin"

    def changes(self, machine):
        """The name for what this machine has written, see bridge.py. Another
        data folder can have a machine with the same id."""
        folder = os.path.normcase(self.folder.resolve())
        return f"{machine.id}-{zlib.crc32(folder.encode()):08x}"

    def save_settings(self):
        write_json(self.folder / "settings.json", self.settings)


def find_dumps(board, folder):
    """Return {kind: [(path, Info)]}, the best guess first"""
    found = {}
    for path, info in images.search(folder):
        found.setdefault(info.kind, []).append((path, info))
    for candidates in found.values():
        # The search gives short names first, so originals before variants
        candidates.sort(key=lambda c: bool(c[1].problem))
    return found


def open_slot(machine, slot):
    """Return the Image of a slot with its replaced partitions"""
    chosen = machine.storage[slot["id"]]
    image = images.Image.open(chosen["path"])
    replaced = {int(n): p for n, p in chosen.get("partitions", {}).items() if p}
    if replaced:
        table = {p.number: p
                 for p in images.partition_table(image.read(images.SECTOR))}
        for number, path in sorted(replaced.items()):
            if number not in table:
                raise images.ImageError(f"There is no partition {number}")
            image = image.replace(table[number], images.Image.open(path))
        for f in image.files.values():
            f.close()
    if image.size % images.SECTOR:
        raise images.ImageError("The size is not a whole number of sectors")
    return image


def pair_qspi(machine, qspi, emmc, output):
    """Return a QSPI file whose records match the eMMC

    The bootloader refuses an eMMC from another software version than that of
    the flash. The dumps stay as they are: the changes go to a copy.
    """
    with qspi, emmc:
        original = qspi.read(qspi.size)
        paired = bytearray(original)
        match_qspi.match(paired, emmc, log=lambda _: None)
    if paired == original:
        return None
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(paired)
    return str(output)


def prepare(library, machine):
    """Check a machine and return the start request for the bridge.

    Takes a second or so, as checksums of the eMMC are calculated.
    """
    board = library.boards.get(machine.board)
    if not board:
        raise SetupError(f"The model “{machine.board}” is not installed")
    drives, opened = [], {}
    for slot in board["storage"]:
        path = machine.file(slot["id"])
        if not path:
            if slot.get("required"):
                raise SetupError(f"{slot['name']}: choose a file first")
            continue
        try:
            info = images.identify(path)
            drive = {"name": slot["id"], "interface": slot["interface"]}
            if info and info.format != "raw":
                drives.append({**drive, "path": path, "format": info.format})
                continue
            image = opened[slot["id"]] = open_slot(machine, slot)
        except images.ImageError as error:
            raise SetupError(f"{slot['name']}: {error}\n{path}") from error
        if len(image.extents) == 1:
            drives.append({**drive, "path": path, "format": "raw"})
        else:
            drives.append({**drive, "extents": [asdict(e)
                                                for e in image.extents]})
    for slot in board["storage"]:
        other = slot.get("pair_with")
        if slot["id"] in opened and other in opened:
            try:
                paired = pair_qspi(machine, opened[slot["id"]], opened[other],
                                   library.cache(machine))
            except (ValueError, OSError, images.ImageError) as error:
                raise SetupError(f"{slot['name']} does not belong to this "
                                 f"dump: {error}") from error
            if paired:
                drive = next(d for d in drives if d["name"] == slot["id"])
                drive.pop("extents", None)
                drive.update(path=paired, format="raw")
    arguments = []
    for option in board["options"]:
        value = machine.options.get(option["id"], option.get("default"))
        for choice in option["choices"]:
            if choice["id"] == value:
                arguments += choice.get("args", [])
    if machine.debug_port:
        arguments += ["-gdb", f"tcp:127.0.0.1:{machine.debug_port}"]
        if machine.debug_wait:
            arguments.append("-S")
    return {
        "id": machine.id, "name": machine.name, "machine": board["machine"],
        "build": build_folder(library.settings),
        "changes": library.changes(machine), "read_only": machine.read_only,
        "drives": drives, "screens": board["screens"],
        "graphics": machine.graphics, "sound": machine.sound,
        "hardware_log": machine.hardware_log,
        "agent": str(ROOT / "agent" / "coconut-agent.exe")
                 if machine.agent and board.get("agent") else "",
        "args": arguments + split_arguments(machine.arguments),
    }


def split_arguments(text):
    import shlex
    try:
        return shlex.split(text)
    except ValueError as error:
        raise SetupError(f"QEMU arguments: {error}") from error
