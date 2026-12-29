"""Finds the processes and modules of Windows CE 7 in a running machine.

The kernel keeps them in lists. Its data page is at a fixed address and says
where those start, so this needs no addresses of a certain firmware. Lists can
change while they are read: what does not make sense ends the reading.
"""
from dataclasses import dataclass, field
import re
import struct
import time

from . import memory

KERNEL_DATA = 0xffffc800
PROCESSES = KERNEL_DATA + 0x300     # the first entry of the kernel's table
# The other cores have theirs in the order in which they have started
OTHER_CORES, CORE_SIZE = 0xfffd9800, 0x2000
# The process whose memory the core sees, and the one it runs. They differ in
# the kernel, which leaves the memory of the last program in place
CORE_NUMBER, CORE_SEES, CORE_RUNS = 0x14, 0x1c, 0x20
KERNEL = 0x80000000
MOST = 2000                         # entries in a list
NAME_SIZE = 128                     # bytes
READ_AGAIN = 30                     # seconds, also what seems unchanged

# In a process
NEXT, ID, NAME, TABLE, BASE, SIZE, MODULES = (
    0x00, 0x0c, 0x20, 0x2c, 0x74, 0x78, 0x160)
# In a module. Its list is that of the kernel's process
MODULE_BASE, MODULE_SIZE, MODULE_NAME = 0x14, 0x28, 0x70
MODULE_LINK = 0x08                  # in an entry of a list: the module

# The kernel is in none of the lists, but is the first in the table of contents
# of the image. The entry has the address of its header
SIGNATURE, SIGNATURE_AT = 0x43454345, KERNEL + 0x40
CONTENTS_SIZE, ENTRY_NAME, ENTRY_HEADER = 84, 0x10, 0x14
HEADER_BASE, HEADER_SIZE = 0x08, 0x14
# Where each has the places of its export table and so on, see symbols.py
PROCESS_TABLES, MODULE_TABLES, HEADER_TABLES = 0x88, 0x38, 0x24

# Threads are in a list of their process. While one is in a call of the kernel,
# it has a record of where it came from. The registers are those from the last
# time that it lost its core, starting with PSR and R0
THREADS = 0x10
CURRENT_THREAD = 0x24               # in the data of a core
THREAD_OWNER, THREAD_SEES, THREAD_CALL, THREAD_ID, THREAD_REGISTERS = (
    0x08, 0x14, 0x18, 0x28, 0x60)
THREAD_SIZE = THREAD_REGISTERS + 17 * 4


@dataclass
class Module:
    name: str
    base: int
    size: int
    tables: int = 0


@dataclass
class Process:
    address: int
    id: int
    name: str
    base: int
    size: int
    table: int                      # physical address of its page table
    modules: list = field(default_factory=list)

    @property
    def kernel(self):
        return self.base >= KERNEL

    @property
    def program(self):
        """Itself, as a module"""
        return Module(self.name, self.base, self.size,
                      self.address + PROCESS_TABLES)

    def find(self, address):
        """The module at an address, or None"""
        everything = [self.program] * (not self.kernel) + self.modules
        # The size of the kernel includes room that others are in
        return max((m for m in everything
                    if m.base <= address < m.base + m.size),
                   key=lambda m: m.base, default=None)


class NotFound(Exception):
    """The lists are not there, or not as expected"""


class Windows:
    """What is known about the programs of one run. Reading takes many
    questions to QEMU, so it goes on in the background."""

    def __init__(self, session):
        self.session = session
        self.pages = {}             # of the kernel: virtual to physical
        self.space = None           # memory.Space, while the IHU stands still
        self.known = {}             # module address: Module
        self.lists = {}             # process: (ends of its list, modules)
        self.processes = []
        # For each core, the Process that it sees and the one that it runs
        self.cores = []
        self.records = {}           # core number: address of its data
        self.read_at = 0
        self.busy = False

    @property
    def kernel(self):
        return next((p for p in self.processes if p.kernel), None)

    def seen(self, core):
        return self.cores[core][0] if core < len(self.cores) else None

    def running(self, core):
        return self.cores[core][1] if core < len(self.cores) else None

    def find(self, address, process):
        """The module at an address that a process sees, or None"""
        owner = self.kernel if address >= KERNEL else process
        return owner and owner.find(address)

    def named(self, name):
        return next((p for p in self.processes if p.name == name), None)

    def look(self, core, done):
        """done((Process that the core sees, the one that it runs)), of this
        moment. Both can be None"""
        def arrived(data):
            found = None, None
            if data:
                by_address = {p.address: p for p in self.processes}
                found = tuple(by_address.get(a)
                              for a in struct.unpack("<2I", data))
            done(found)

        if core in self.records:
            self.ask(self.records[core] + CORE_SEES, 8, arrived)
        else:
            done((None, None))

    def describe(self, address, process):
        found = self.find(address, process)
        return f"{found.name} + {address - found.base:X}" if found else ""

    def parse(self, text, process):
        """The address of e.g. coredll.dll+1234, or None"""
        parts = re.fullmatch(
            r"\s*([\w.\-]+?)\s*(?:\+\s*(?:0[xX])?([0-9a-fA-F]{1,8}))?\s*",
            text)
        if not parts:
            return None
        wanted = parts[1].lower()
        for owner in filter(None, (process, self.kernel)):
            for module in ([] if owner.kernel else [owner]) + owner.modules:
                name = module.name.lower()
                if wanted in (name, name.rpartition(".")[0]):
                    return module.base + int(parts[2] or "0", 16)
        return None

    def refresh(self, cores, done):
        """done(error) is called at the end, unless this is still busy"""
        if self.busy:
            return
        self.busy = True
        if time.monotonic() - self.read_at > READ_AGAIN:
            # A module can leave the middle of a list, which does not show
            self.read_at = time.monotonic()
            self.lists.clear()
            self.known.clear()

        def work():
            try:
                yield from self.scan(cores)
            except NotFound as problem:
                self.forget()
                return str(problem)
            except struct.error:
                self.forget()
                return "The list of programs has changed"

        def finished(error):
            self.busy = False
            done(error)

        memory.run(work(), self.ask, finished)

    def forget(self):
        for known in (self.pages, self.known, self.lists):
            known.clear()

    # Reading: address and size are yielded, and the bytes or None come back

    def ask(self, address, size, reply):
        if self.space:
            self.space.ask(address, size, reply)
            return
        page = address & ~(memory.PAGE - 1)
        place = self.pages.get(page)
        fits = address + size <= page + memory.PAGE

        def arrived(pieces, error):
            data = b"".join(piece[1] or b"" for piece in pieces)
            reply(data if len(data) == size else None)

        def translated(place, error):
            if place is not None:
                self.pages[page] = place
            memory.read(self.session, address, size, False, 0, arrived)

        if place is not None and fits:
            # It is known to be memory, so one question is enough
            memory.read_known(self.session, place + address - page, size,
                              lambda data, _: reply(data))
        else:
            memory.translate(self.session, page, 0, translated)

    @staticmethod
    def words(address, count):
        data = yield address, count * 4
        if data is None:
            raise NotFound("Windows has not started yet")
        return struct.unpack(f"<{count}I", data)

    def text(self, address):
        size = min(NAME_SIZE, memory.PAGE - address % memory.PAGE)
        data = yield address, size & ~1
        if data and size < NAME_SIZE and b"\0\0" not in data[-2:]:
            data += (yield address + size, NAME_SIZE - size) or b""
        name = (data or b"").decode("utf-16-le", "replace").partition("\0")[0]
        if not name.isprintable():
            raise NotFound("The list of programs has changed")
        return name

    def scan(self, cores):
        first, = yield from self.words(PROCESSES, 1)
        processes, address = [], first
        while address >= KERNEL and len(processes) < MOST:
            head = yield from self.words(address, SIZE // 4 + 1)
            name = yield from self.text(head[NAME // 4])
            table = head[TABLE // 4]
            if table & ~(memory.PAGE - 1) not in self.pages:
                yield table, 4      # only for its physical address
            processes.append(Process(
                address, head[ID // 4], name, head[BASE // 4],
                head[SIZE // 4], self.pages.get(table)))
            address = head[NEXT // 4]
            if address == first:
                break
        else:
            raise NotFound("Windows has not started yet")
        by_address = {p.address: p for p in processes}
        found = [(None, None)] * cores
        for core in range(cores):
            data = KERNEL_DATA if not core else \
                OTHER_CORES + (core - 1) * CORE_SIZE
            head = yield from self.words(data, CORE_RUNS // 4 + 1)
            number = head[CORE_NUMBER // 4]
            if number < cores:
                self.records[number] = data
                found[number] = (by_address.get(head[CORE_SEES // 4]),
                                 by_address.get(head[CORE_RUNS // 4]))
        # The names are useful before all modules are known
        before = {(p.address, p.id): p.modules for p in self.processes}
        for process in processes:
            process.modules = before.get((process.address, process.id), [])
        self.processes, self.cores = processes, found
        first = [p for p in processes
                 if p.kernel or any(p in pair for pair in found)]
        for process in first + [p for p in processes if p not in first]:
            process.modules = yield from self.scan_modules(process)
        there = {(p.address, p.id) for p in processes}
        self.lists = {k: v for k, v in self.lists.items() if k in there}

    def scan_kernel(self):
        signature, contents = yield from self.words(SIGNATURE_AT, 2)
        if signature != SIGNATURE:
            return []
        entry = yield from self.words(contents + CONTENTS_SIZE, 8)
        data = yield entry[ENTRY_NAME // 4], 16
        header = yield from self.words(entry[ENTRY_HEADER // 4], 6)
        name = (data or b"").partition(b"\0")[0].decode("latin-1")
        return [Module(name, header[HEADER_BASE // 4],
                       header[HEADER_SIZE // 4],
                       entry[ENTRY_HEADER // 4] + HEADER_TABLES)]

    def scan_modules(self, process):
        end = process.address + MODULES
        address, last = ends = yield from self.words(end, 2)
        key = process.address, process.id
        if key in self.lists and self.lists[key][0] == ends:
            return self.lists[key][1]
        modules = []
        if process.kernel:
            modules += yield from self.scan_kernel()
        while address != end:
            if address < KERNEL or len(modules) == MOST:
                raise NotFound("The list of modules has changed")
            address, _, module = yield from self.words(address, 3)
            found = yield from self.scan_module(module)
            if process.kernel == (found.base >= KERNEL):
                modules.append(found)
        modules.sort(key=lambda m: m.base)
        self.lists[key] = ends, modules
        return modules

    def scan_module(self, address):
        # Modules stay where they are, and most of them for the whole run
        if address in self.known:
            return self.known[address]
        if address < KERNEL:
            raise NotFound("The list of modules has changed")
        head = yield from self.words(address, MODULE_NAME // 4 + 1)
        name = yield from self.text(head[MODULE_NAME // 4])
        self.known[address] = Module(name, head[MODULE_BASE // 4],
                                     head[MODULE_SIZE // 4],
                                     address + MODULE_TABLES)
        return self.known[address]
