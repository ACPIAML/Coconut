"""Names for addresses in the modules of the IHU.

They come from the modules themselves:

* the names that a module exports
* the table of all its functions, which Windows CE needs for exceptions. It has
  no names, but says where a function starts and how it builds up the stack
* the type information of C++, which tells the class of virtual functions

and from files and names that the user has added for a module.

Windows CE only has those parts of a module in memory that were used. The ones
in the image (NK) are read from there, as it is in memory, too.
"""
from bisect import bisect_right
import csv
from dataclasses import dataclass
import re
import struct
import sys

from . import arm, lzx, nk

PIECE = 0x8000                      # bytes read at once
EXPORTS, FUNCTIONS = 0x00, 0x18     # in the places of tables: address and size
PAGE = nk.PAGE
IN_PAGE = PAGE // 8                 # functions in a page of the table
FURTHEST = 0x8000                   # to look for the start of a function


@dataclass
class Function:
    start: int                  # an offset in the module
    size: int                   # 0: not known
    prologue: int               # instructions that build up the stack


class Table:
    """What is known about one module"""

    def __init__(self, module, contents):
        self.module, self.contents = module, contents
        self.place, self.count = 0, 0   # of the table of functions
        self.pages = {}         # number of a page of it: functions, or None
        self.guessed = {}       # offset: Function, if there is no table
        self.names = {}         # offset: name, as in the module
        self.classes = {}       # offset: name of a virtual function
        self.classes_read = False
        self.own = {}           # offset: name from the user
        self.offsets = {}       # name in lower case: offsets
        self.order = []         # all offsets with names, sorted

    def index(self):
        self.offsets = {}
        everything = {**self.classes, **self.names, **self.own}
        for offset, name in everything.items():
            for form in {name.lower(), short(name).lower()}:
                self.offsets.setdefault(form, []).append(offset)
        self.order = sorted(everything)

    def page(self, i):
        if i not in self.pages:
            size = min(PAGE, self.count * 8 - i * PAGE)
            data = yield from self.contents.read(self.place + i * PAGE, size)
            self.pages[i] = data and [
                Function(address - self.module.base & arm.WORD,
                         (bits >> 8 & 0x3fffff) * (4 if bits >> 30 & 1 else 2),
                         bits & 0xff)
                for address, bits in struct.iter_unpack("<2I", data)]
        return self.pages[i]

    def look_up(self, offset):
        """The Function around an offset, or None. A generator: it yields
        (address, size) and gets the bytes. function() knows it afterwards"""
        low, high = 0, -(-self.count // IN_PAGE)
        while high - low > 1:
            middle = (low + high) // 2
            page = yield from self.page(middle)
            if not page:
                break
            if page[0].start <= offset:
                low = middle
            else:
                high = middle
        else:
            if high:
                yield from self.page(low)
        found = self.function(offset)
        if not found and (not self.count or None in self.pages.values()):
            found = yield from self.guess(offset)
        return found

    def guess(self, offset):
        """Without a table: from the code before, as far as it is there"""
        first = offset & ~3
        while first >= 0 and offset - first < FURTHEST:
            data = yield self.module.base + (first & ~63), (first & 63) + 4
            if not data:
                break
            words = arm.words_of(data)
            for i in range(len(words) - 1, -1, -1):
                if words[i] & 0xffff4000 == 0xe92d4000 or \
                        words[i] & 0xffff0fff == 0xe52d0004 and \
                        words[i] >> 12 & 15 == arm.LR:
                    place = (first & ~63) + i * 4
                    return (yield from self.guess_start(place, offset))
            first = (first & ~63) - 4
        return None

    def guess_start(self, place, offset):
        """place is where the return address goes to the stack"""
        data = yield self.module.base + place - 8 & arm.WORD, 48
        words = arm.words_of(data) if data else ()
        if not words:
            return None
        begin = 2
        while begin and (words[begin - 1] == 0xe1a0c00d or
                         words[begin - 1] & 0xfffffff0 == 0xe92d0000):
            begin -= 1          # mov ip, sp and push {r0-r3}
        end = 3
        while end < len(words) and stack_code(words[end]):
            end += 1
        found = Function(place + (begin - 2) * 4, 0, end - begin)
        self.guessed[found.start] = found
        self.guessed[offset] = found
        return found

    def function(self, offset):
        """What look_up() has found before, or None"""
        for page in self.pages.values():
            if page and page[0].start <= offset:
                i = bisect_right(page, offset, key=lambda f: f.start) - 1
                if offset < page[i].start + page[i].size:
                    return page[i]
        return self.guessed.get(offset)

    def name(self, offset):
        """The name of what starts there, or None"""
        return self.own.get(offset) or (
            short(self.names[offset]) if offset in self.names
            else self.classes.get(offset))

    def nearest(self, offset):
        """(name, distance) of the function around an offset, or None"""
        function = self.function(offset)
        i = bisect_right(self.order, offset) - 1
        if function:
            # A name of the user can be in the middle, too
            if i >= 0 and self.order[i] >= function.start:
                return self.name(self.order[i]), offset - self.order[i]
            # As Ghidra and others do for a function without a name
            return f"sub_{self.module.base + function.start:08X}", \
                offset - function.start
        if i >= 0 and offset == self.order[i]:
            return self.name(offset), 0
        return None


def stack_code(word):
    """Whether an instruction is one that arm.undo() has to know of"""
    return (word & 0xffff0000 == 0xe92d0000 or          # push
            word & 0xffbf0e00 == 0xed2d0a00 or          # vpush
            word & 0xffff0000 in (0xe24d0000, 0xe28d0000) or
            word & 0xffff0fff == 0xe1a0000d or          # mov r, sp
            word & 0xfffffff0 == 0xe04dd000)


# C++ names

def decorated(name):
    return name.startswith("?")


def undecorate(name, flags):
    """With the help of Windows, or None"""
    try:
        import ctypes
        text = ctypes.create_string_buffer(1024)
        library = ctypes.WinDLL("dbghelp")
        if library.UnDecorateSymbolName(name.encode(), text, len(text),
                                        flags):
            return text.value.decode("latin-1")
    except (AttributeError, ImportError, OSError, UnicodeError):
        pass                    # Not on Windows
    return None


def short(name, known={}):
    """Without arguments and such, as in Class::function"""
    if not decorated(name):
        return name
    if name not in known:
        found = undecorate(name, 0x1000) if sys.platform == "win32" else None
        if not found or decorated(found):
            # Enough for functions of classes without templates
            parts = re.fullmatch(r"\?([A-Za-z_]\w*)@((?:\w+@)*)@.*", name)
            found = "::".join([*parts[2].split("@")[-2::-1], parts[1]]) \
                if parts else name
        known[name] = found.replace("`", "").replace("'", "")
    return known[name]


def full(name):
    """With everything that the name says"""
    if not decorated(name) or sys.platform != "win32":
        return name
    return undecorate(name, 0) or name


def class_name(name):
    """From the type information of a class, as in .?AVNString@@"""
    return short("??_7" + name[4:] + "6B@").removesuffix("::vftable")


# Reading. As in ce.py, address and size are yielded and the bytes come back

class Contents:
    """A module as it was before it ran: from the image, or what is in memory"""

    def __init__(self, module, sections=()):
        self.module, self.sections = module, sections
        self.ends = {}          # section: ends of its compressed pages
        self.unpacked = {}      # address of a page: bytes

    def read(self, offset, size):
        """None if a part is missing"""
        data = b""
        while len(data) < size:
            at = offset + len(data)
            part = yield from self.piece(at, min(
                PIECE - at % PIECE, size - len(data)))
            if part is None:
                return None
            data += part
        return data

    def piece(self, offset, size):
        for section in self.sections:
            inside = offset - section.rva
            if not 0 <= inside < section.size:
                continue
            if section.flags & nk.SECTION_WRITABLE:
                break
            if section.flags & nk.SECTION_COMPRESSED and \
                    section.stored < section.size:
                page = yield from self.page(section, inside // PAGE)
                return page and page[inside % PAGE:][:size]
            if inside < section.stored:
                return (yield section.data + inside,
                        min(size, section.stored - inside))
            break
        return (yield self.module.base + offset,
                min(size, PAGE - offset % PAGE))

    def page(self, section, i):
        """See nk.unpack_pages()"""
        count = -(-section.size // PAGE)
        if section.rva not in self.ends:
            data = yield section.data, 3 + 3 * count
            self.ends[section.rva] = data and [3 + 3 * count] + [
                int.from_bytes(data[3 * j:3 * j + 3], "little")
                for j in range(1, count + 1)]
        ends = self.ends[section.rva]
        if not ends or not 0 <= ends[i + 1] - ends[i] <= PAGE:
            return None
        place = section.data + ends[i]
        if place not in self.unpacked:
            size = min(PAGE, section.size - i * PAGE)
            data = yield place, max(1, ends[i + 1] - ends[i])
            if data and ends[i + 1] == ends[i]:
                data = bytes(size)
            elif data and len(data) != size:
                try:
                    head, _, stored, whole = struct.unpack_from("<4I", data)
                    data = lzx.unpack(data[head:head + stored], whole)
                except (ValueError, IndexError, struct.error):
                    data = None
            self.unpacked[place] = data
        return self.unpacked[place]


def image_modules():
    """{(name in lower case, base): sections} of the modules in the image"""
    found = {}
    head = yield nk.BASE + nk.MARK, 8
    if not head or head[:4] != b"ECEC":
        return found
    toc, = struct.unpack_from("<I", head, 4)
    header = yield toc, nk.TOC_SIZE
    if not header:
        return found
    count, = struct.unpack_from("<I", header, nk.MODULES)
    entries = (yield toc + nk.TOC_SIZE, min(count, 5000) * nk.MODULE) or b""
    for _, _, _, _, name, e32, o32, _ in struct.iter_unpack("<8I", entries):
        text = yield name, 64
        head = yield e32, 12
        if not text or not head:
            continue
        sections, base = struct.unpack("<H6xI", head)
        data = yield o32, sections * nk.O32
        if data:
            name = text.partition(b"\0")[0].decode("latin-1").lower()
            found[name, base] = [nk.Section(*s) for s in
                                 struct.iter_unpack("<6I", data)]
    return found


def load(module, sections=()):
    """The Table of a module, without the names of classes"""
    contents = Contents(module, sections)
    table = Table(module, contents)
    data = yield module.tables, FUNCTIONS + 8
    if not data:
        return table
    places = struct.unpack("<8I", data)
    start, size = places[FUNCTIONS // 4:FUNCTIONS // 4 + 2]
    if 0 < start < module.size and size < module.size:
        table.place, table.count = start, size // 8
        if size >= 8:
            # The end can be filled up with zeros
            last = yield from table.page((table.count - 1) // IN_PAGE)
            while last and last[-1].size == 0:
                last.pop()
            if last == []:
                table.count = (table.count - 1) // IN_PAGE * IN_PAGE
    start, size = places[EXPORTS // 4:EXPORTS // 4 + 2]
    if 40 <= size < module.size and 0 < start < module.size:
        table.names = yield from exports(module, contents, start, size)
    return table


def exports(module, contents, start, size):
    data = b""
    while len(data) < size:
        part = min(PIECE, size - len(data))
        # What is not in memory leaves a gap, so that the rest counts
        data += (yield from contents.read(start + len(data), part)) or \
            bytes(part)
    _, _, _, _, _, count, named, functions, names, numbers = \
        struct.unpack_from("<10I", data)
    if max(count, named) > 0x10000:
        return {}

    def part(offset, size):
        # Usually all of it is in one place
        if start <= offset and offset + size <= start + len(data):
            return data[offset - start:offset - start + size]
        return (yield from contents.read(offset, size)) or bytes(size)

    functions = struct.unpack(f"<{count}I",
                              (yield from part(functions, count * 4)))
    names = struct.unpack(f"<{named}I", (yield from part(names, named * 4)))
    numbers = struct.unpack(f"<{named}H",
                            (yield from part(numbers, named * 2)))
    found = {}
    for place, i in zip(names, numbers):
        if not start <= place < start + len(data) or i >= count:
            continue
        offset = functions[i]
        # What is in this table is the name of a function in another module
        if 0 < offset < module.size and \
                not start <= offset < start + len(data):
            place -= start
            end = data.find(b"\0", place)
            if end > place:
                found.setdefault(offset, data[place:end].decode("latin-1"))
    return found


def classes(table):
    """{offset: name} of virtual functions, after the class they come from.
    Only for modules in the image, as it takes all of their data"""
    base = table.module.base
    readable = [s for s in table.contents.sections
                if not s.flags & nk.SECTION_WRITABLE and s.stored]
    code = next((s for s in readable if s.flags & 0x20), None)
    parts = [s for s in readable
             if not s.flags & (0x20 | nk.SECTION_COMPRESSED)]
    if not code or not parts:
        return {}
    first, last = base + code.rva, base + code.rva + code.size
    users = {}                  # function: [(classes, place in the table)]
    families = {}               # address of type information: classes

    def words(address, count):
        data = yield from table.contents.read(address - base, count * 4)
        return struct.unpack(f"<{count}I", data) if data else (0,) * count

    def type_name(address):
        # Of a class as in .?AVNString@@, in the data that can be written
        if not base <= address < base + table.module.size:
            return ""
        text = b""
        while b"\0" not in text and len(text) < 512:
            more = yield from table.contents.read(address - base + 8 +
                                                  len(text), 64)
            if not more:
                return ""
            text += more
        text = text.partition(b"\0")[0].decode("latin-1")
        return text if text.startswith(".?A") else ""

    def family_of(locator):
        """A class and all that it is made of, itself first"""
        zero, offset, _, _, tree = yield from words(locator, 5)
        if zero or offset or not base <= tree < base + table.module.size:
            return ()           # or of a second base class
        _, _, count, array = yield from words(tree, 4)
        if not 0 < count < 200 or \
                not base <= array < base + table.module.size:
            return ()
        found = []
        for description in (yield from words(array, count)):
            if not base <= description < base + table.module.size:
                return ()
            kind, = yield from words(description, 1)
            found.append(kind)
        return tuple(found)

    for section in parts:
        start, size = base + section.rva, min(section.size, section.stored)
        before, family, place = 0, (), 0
        for at in range(0, size & ~3, PIECE):
            piece = yield from words(start + at, min(PIECE, size - at) // 4)
            for word in piece:
                if first <= word < last and not word & 3:
                    if before and not first <= before < last:
                        if before not in families:
                            families[before] = \
                                (yield from family_of(before)) \
                                if start <= before < start + size and \
                                not before & 3 else ()
                        family, place = families[before], 0
                    if family:
                        users.setdefault(word - base, []).append(
                            (family, place))
                        place += 1
                else:
                    family = ()
                before = word
    found, names = {}, {}
    for offset, entries in users.items():
        # The class that all others are made from. Without one, the linker has
        # used the same code for functions that have nothing in common
        family, place = min(entries, key=lambda e: len(e[0]))
        if all(family[0] in other and place == p for other, p in entries):
            if family[0] not in names:
                text = yield from type_name(family[0])
                names[family[0]] = text and class_name(text)
            if names[family[0]]:
                found[offset] = f"{names[family[0]]}::virtual_{place}"
    return found


# Files of the user

def read_file(path, base):
    """{offset: name}. It can be the map file of a linker, the table of symbols
    that Ghidra saves as CSV, or lines with an address and a name. Raises
    OSError and ValueError"""
    with open(path, encoding="utf-8-sig", errors="replace", newline="") as f:
        text = f.read(200_000_000)
    lines = text.splitlines()
    preferred = re.search(r"Preferred load address is ([0-9A-Fa-f]{8})", text)
    if preferred:
        start = int(preferred[1], 16)
        rows = [(m[2], m[1]) for line in lines
                if (m := re.match(r" [0-9A-Fa-f]{4}:[0-9A-Fa-f]{8}\s+(\S+)\s+"
                                  r"([0-9A-Fa-f]{8,16})\b", line))]
    else:
        start = base
        rows = list(csv_rows(lines)) or [
            m.groups() for line in lines
            if (m := re.match(r"\s*(?:0x)?([0-9A-Fa-f]{1,8})\s+"
                              r"(?:[A-Za-z]\s+)?(\S.*?)\s*$", line))]
    names = {}
    for address, name in rows:
        offset = int(address, 16) - start
        if 0 <= offset < 0x80000000:
            names.setdefault(offset, name)
    if not names:
        raise ValueError("there are no names for this module in it")
    return names


def csv_rows(lines):
    if not lines or "," not in lines[0]:
        return
    head = [name.strip().lower() for name in next(csv.reader(lines[:1]))]
    try:
        name = head.index("name")
        place = next(i for i, h in enumerate(head)
                     if h in ("location", "address", "entry point"))
    except (StopIteration, ValueError):
        return
    space = head.index("namespace") if "namespace" in head else None
    for row in csv.reader(lines[1:]):
        if len(row) == len(head) and re.fullmatch(
                r"(?:0x)?[0-9A-Fa-f]{1,8}", row[place]):
            if row[name].startswith(("FUN_", "LAB_", "DAT_", "PTR_",
                                     "switchD")):
                continue        # made up by Ghidra
            within = row[space] if space is not None else ""
            yield row[place], row[name] if within in ("", "Global") else \
                f"{within}::{row[name]}"


class Symbols:
    """The tables of all modules, of one run"""

    def __init__(self, machine):
        self.machine = machine
        self.tables = {}        # (name, base): Table
        self.image = None       # see image_modules()

    @staticmethod
    def key(module):
        return module.name.lower(), module.base

    def table(self, module):
        """What was read before, or None"""
        return self.tables.get(self.key(module))

    def load(self, module):
        """The Table of a module. A generator, see Contents"""
        key = self.key(module)
        if key not in self.tables:
            if self.image is None:
                self.image = yield from image_modules()
            table = yield from load(module, self.image.get(key, ()))
            if key not in self.tables:
                self.tables[key] = table
                self.add_own(table)
        return self.tables[key]

    def load_classes(self, table):
        """The slower part"""
        if not table.classes_read:
            table.classes_read = True
            table.classes = yield from classes(table)
            table.index()

    def add_own(self, table):
        """The names of the user. Returns why a file was not read"""
        saved = self.machine.symbols.get(table.module.name.lower(), {})
        table.own, problem = {}, ""
        if path := saved.get("file"):
            try:
                table.own.update(read_file(path, table.module.base))
            except OSError as error:
                problem = error.strerror
            except ValueError as error:
                problem = str(error)
        table.own.update({int(offset, 16): name for offset, name
                          in saved.get("names", {}).items()})
        table.index()
        return problem

    def describe(self, module, address):
        """As in coredll.dll!CreateFileW + 1C"""
        offset = address - module.base
        table = self.table(module)
        found = table and table.nearest(offset)
        if not found:
            return f"{module.name} + {offset:X}"
        name, distance = found
        return f"{module.name}!{name}" + (f" + {distance:X}" if distance
                                          else "")

    def find(self, module, name):
        """The addresses with a name"""
        table = self.table(module)
        return sorted({module.base + offset for offset
                       in table.offsets.get(name.lower(), ())}) \
            if table else []


def show_code(data, address, describe):
    """[(address, name, operands, comment)]. describe(address) gives the name
    of a place, or an empty text"""
    rows = []
    for i, word in enumerate(arm.words_of(data)):
        place = address + i * 4
        name, operands = arm.text(word, place)
        target = arm.branch_target(word, place)
        constant = arm.literal(word, place)
        comment = describe(target) if target is not None else ""
        if constant is not None:
            at = constant - address
            if 0 <= at < len(data) - 3:
                value, = struct.unpack_from("<I", data, at)
                comment = f"= {value:08X}  {describe(value)}".rstrip()
        rows.append((place, name, operands, comment))
    return rows
