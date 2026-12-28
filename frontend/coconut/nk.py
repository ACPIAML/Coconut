"""The Windows CE image (NK): reading what is in it, and replacing files.

An image is changed for one start only. Nothing here writes to a dump: the
parts of the image that differ go to a new file, and the rest is still read
from the dump. See docs/firmware.md for the format.
"""
import array
from dataclasses import dataclass
import struct
import sys

from . import ROOT, images, lzx
from .images import Extent, Image, size_text

sys.path.append(str(ROOT / "tools"))
from nk_unpack import HEADER, SLOT, lz4_block  # noqa: E402

BASE = 0x80000000           # where the bootloader puts the image
MARK, TOC_POINTER = 0x40, 0x44
PAGE = 0x1000
# What the bootloader can load, and data for a slot that is not compressed
MOST_SLOTS = 0xc500000 // SLOT
SLOT_DATA = 0x3f0000

TOC_SIZE, MODULE, FILE = 0x54, 32, 28
PHYSICAL_LAST, MODULES, RAM_START, FILES = 0x0c, 0x10, 0x14, 0x30
COMPRESSED_FILE = 0x800
SECTION_COMPRESSED, SECTION_WRITABLE = 0x2000, 0x80000000
E32, O32 = 0x70, 24
E32_UNITS = 0x24            # nine pairs of address and size
RELOCATIONS, DEBUG, SECURITY = 5, 6, 4
# They run before anything that could load a replacement the usual way
FIXED = ("nk.exe", "kernel.dll", "kitl.dll")
ARM = (0x1c0, 0x1c2)


class NkError(Exception):
    pass


@dataclass
class Entry:
    """A module or a plain file in the image"""
    name: str
    module: bool
    place: int          # of its entry in the table of contents
    size: int
    attributes: int
    data: int           # address of e32, or of the data
    sections: int = 0   # address of o32
    stored: int = 0     # size of the data in the image


@dataclass
class Section:
    size: int
    rva: int
    stored: int
    data: int
    address: int
    flags: int


def words(data):
    data += bytes(-len(data) % 4)
    return sum(array.array("I", data)) & 0xffffffff


def make_slot(data):
    """A slot with one LZ4 block that only has literals"""
    count = len(data)
    block = b"\xf0" + b"\xff" * ((count - 15) // 255) + \
        bytes([(count - 15) % 255]) + data if count >= 15 else \
        bytes([count << 4]) + data
    rest = struct.pack("<2I", count, HEADER + len(block)) + block
    rest += bytes(SLOT - 4 - len(rest))
    return struct.pack("<I", words(rest)) + rest


class Nk:
    """An image in slots, or one that is not compressed"""

    def __init__(self, source, offset=0):
        self.source = source
        self.offset = offset
        self.slots = []         # (offset in source, address, size)
        self.unpacked = {}
        self.raw = None
        start = self.at(0, 0x48)
        if start[:7] == b"B000FF\n":
            self.raw = self.records()
        elif start[MARK:MARK + 4] == b"ECEC":
            self.raw = self.at(0, source.size - offset)
        self.end = BASE
        if self.raw:
            self.end += len(self.raw)
        else:
            self.add_slot()
        if self.read(BASE + MARK, 4) != b"ECEC":
            raise NkError("This is not a Windows CE image")
        self.toc, place = struct.unpack("<2I", self.read(BASE + TOC_POINTER,
                                                         8))
        if self.toc != BASE + place:
            raise NkError("This image is made for another place in memory")
        # What follows the last slot is left from other data
        while not self.raw and self.end < self.toc + TOC_SIZE:
            self.add_slot()
        first, last = struct.unpack("<2I", self.read(self.toc + 8, 8))
        while not self.raw and self.end < last:
            self.add_slot()
        if first != BASE or last > self.end:
            raise NkError("The image is incomplete")
        self.last = last
        self.ram, = struct.unpack("<I", self.read(self.toc + RAM_START, 4))
        self.entries = self.contents()

    @classmethod
    def open(cls, path):
        image = Image.open(path)
        try:
            return cls(image)
        except BaseException:
            image.__exit__()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.source.__exit__()

    def at(self, position, length):
        self.source.seek(self.offset + position)
        return self.source.read(length)

    def records(self):
        """The format that Platform Builder makes: pieces with addresses"""
        data = self.at(0, self.source.size - self.offset)
        start, size = struct.unpack_from("<2I", data, 7)
        if start != BASE or not 0 < size <= MOST_SLOTS * SLOT:
            raise NkError("This image is made for another place in memory")
        result, position = bytearray(size), 15
        while position + 12 <= len(data):
            address, length, total = struct.unpack_from("<3I", data, position)
            position += 12
            if not address:
                return bytes(result)
            piece = data[position:position + length]
            if len(piece) != length or not \
                    0 <= address - start <= size - length:
                break
            if sum(piece) & 0xffffffff != total:
                raise NkError("A checksum in the image is wrong")
            result[address - start:address - start + length] = piece
            position += length
        raise NkError("The image is incomplete")

    def add_slot(self):
        offset = len(self.slots) * SLOT
        header = self.at(offset, HEADER)
        if len(header) < HEADER:
            raise NkError("The image is incomplete" if self.slots else
                          "This is not a Windows CE image")
        _, size, stored = struct.unpack("<3I", header)
        if not HEADER < stored <= SLOT or not 0 < size <= 255 * SLOT:
            raise NkError("The image is incomplete" if self.slots else
                          "This is not a Windows CE image")
        self.slots.append((offset, self.end, size))
        self.end += size

    def slot(self, index):
        if index not in self.unpacked:
            offset, _, size = self.slots[index]
            data = self.at(offset, SLOT)
            total, _, stored = struct.unpack_from("<3I", data)
            try:
                if words(data[4:]) != total:
                    raise ValueError
                result = bytes(lz4_block(data, HEADER, stored))
                if len(result) != size:
                    raise ValueError
            except (ValueError, IndexError) as error:
                raise NkError("The image is damaged") from error
            self.unpacked[index] = result
        return self.unpacked[index]

    def read(self, address, length):
        if self.raw:
            result = self.raw[address - BASE:address - BASE + length]
        else:
            result = b""
            for index, (_, start, size) in enumerate(self.slots):
                first = max(address, start)
                last = min(address + length, start + size)
                if first < last:
                    result += self.slot(index)[first - start:last - start]
        if address < BASE or len(result) != length:
            raise NkError("The image refers to something that is not in it")
        return bytes(result)

    def text(self, address):
        result = b""
        while b"\0" not in result:
            if len(result) > 512:
                raise NkError("The image is damaged")
            result += self.read(address + len(result),
                                min(32, self.end - address - len(result)))
        return result[:result.index(b"\0")].decode("latin1")

    def contents(self):
        header = self.read(self.toc, TOC_SIZE)
        modules, = struct.unpack_from("<I", header, MODULES)
        files, = struct.unpack_from("<I", header, FILES)
        if modules > 5000 or files > 5000:
            raise NkError("The image is damaged")
        place = self.toc + TOC_SIZE
        table = self.read(place, modules * MODULE + files * FILE)
        result = []
        for i in range(modules):
            at = i * MODULE
            attributes, _, _, size, name, e32, o32, _ = struct.unpack_from(
                "<8I", table, at)
            result.append(Entry(self.text(name), True, place + at, size,
                                attributes, e32, o32))
        for i in range(files):
            at = modules * MODULE + i * FILE
            attributes, _, _, size, stored, name, data = struct.unpack_from(
                "<7I", table, at)
            result.append(Entry(self.text(name), False, place + at, size,
                                attributes, data, stored=stored))
        return result

    def find(self, name, module=None):
        for entry in self.entries:
            if entry.name.lower() == name.lower() and \
                    module in (None, entry.module):
                return entry
        return None

    # Getting files out

    def e32(self, entry):
        return self.read(entry.data, E32)

    def section_list(self, entry):
        count, = struct.unpack_from("<H", self.e32(entry))
        data = self.read(entry.sections, count * O32)
        return [Section(*struct.unpack_from("<6I", data, i * O32))
                for i in range(count)]

    def extract(self, entry):
        """The contents of a file. A module gets the header of a program file,
        for the addresses that it has in the image"""
        if not entry.module:
            data = self.read(entry.data, entry.stored)
            return unpack_pages(data) if entry.stored != entry.size else data
        e32, sections = self.e32(entry), self.section_list(entry)
        pieces = []
        for s in sections:
            data = self.read(s.data, s.stored) if s.stored else b""
            if s.flags & SECTION_COMPRESSED and s.stored < s.size:
                data = unpack_pages(data)
            pieces.append(data)
        return build_pe(e32, sections, pieces)

    def room(self, entry):
        """How much address space a module can take"""
        _, base, size = self.placement(entry)
        others = [self.placement(e)[1] for e in self.entries
                  if e.module and e.place != entry.place]
        if base < 0x100000:     # a program, in a space of its own
            return 0x10000000
        following = [b for b in others if b > base]
        whole = size + 0xffff & ~0xffff
        return min(following) - base if following else whole

    def placement(self, entry):
        entry_point, base, _, _, _, size = struct.unpack_from(
            "<IIHHII", self.e32(entry), 4)
        return entry_point, base, size


def unpack_pages(data):
    """Size, the end of every page's data, and the pages: 3-byte numbers"""
    size = int.from_bytes(data[:3], "little")
    count = -(-size // PAGE)
    ends = [int.from_bytes(data[3 + 3 * i:6 + 3 * i], "little")
            for i in range(count)]
    result, start = [], 3 + 3 * count
    for i, end in enumerate(ends):
        expected = min(PAGE, size - i * PAGE)
        page = data[start:end]
        if len(page) != end - start:
            raise NkError("A compressed file is damaged")
        if not page:
            page = bytes(expected)
        elif len(page) != expected:
            head, _, stored, whole = struct.unpack_from("<4I", page)
            try:
                page = lzx.unpack(page[head:head + stored], whole)
            except (ValueError, IndexError) as error:
                raise NkError("A compressed file is damaged") from error
        if len(page) != expected:
            raise NkError("A compressed file is damaged")
        result.append(page)
        start = end
    return b"".join(result)


# Program files

def build_pe(e32, sections, pieces):
    (count, flags, entry, base, major, minor, stack, size, net, net_size,
     stamp) = struct.unpack_from("<HHIIHHIIIII", e32)
    units = list(struct.iter_unpack("<2I", e32[E32_UNITS:E32_UNITS + 72]))
    subsystem, = struct.unpack_from("<H", e32, 0x6c)
    directories = (units[:9] + [(0, 0)] * 7)[:16]
    # Its place in the image is a file offset otherwise
    directories[SECURITY] = directories[DEBUG] = (0, 0)
    place, _ = directories[RELOCATIONS]
    # The image mostly has no relocation data, but still says where it was
    kept = any(s.rva == place for s in sections)
    if not kept:
        directories[RELOCATIONS] = (0, 0)
    directories[14] = (net, net_size)
    headers = 0x80 + 24 + 224 + 40 * count
    headers = headers + 511 & ~511
    code = sum(s.size for s in sections if s.flags & 0x20)
    optional = struct.pack(
        "<HBBIIIIIIIIIHHHHHHIIIIHHIIIIII", 0x10b, 9, 0, code, 0, 0, entry,
        sections[0].rva if sections else 0, 0, base, PAGE, 512, major, minor,
        0, 0, major, minor, 0, size, headers, 0, subsystem, 0, stack, PAGE,
        0x100000, PAGE, 0, 16)
    optional += b"".join(struct.pack("<2I", *d) for d in directories)
    table, body = b"", b""
    for i, (s, data) in enumerate(zip(sections, pieces)):
        data = data[:max(s.size, 0)] if len(data) > s.size else data
        data += bytes(-len(data) % 512)
        name = b".text" if s.flags & 0x20 and not i else b".s%d" % i
        for index, label in ((2, b".rsrc"), (3, b".pdata")):
            if units[index][0] == s.rva and units[index][1]:
                name = label
        if s.flags & SECTION_WRITABLE:
            name = b".data"
        table += struct.pack("<8s6I2HI", name, s.size, s.rva, len(data),
                             headers + len(body) if data else 0, 0, 0, 0, 0,
                             s.flags & ~SECTION_COMPRESSED)
        body += data
    dos = b"MZ" + bytes(58) + struct.pack("<I", 0x80) + bytes(64)
    coff = struct.pack("<4sHHIIIHH", b"PE\0\0", 0x1c2, count, stamp, 0, 0,
                       len(optional), flags | (0 if kept else 1))
    result = dos + coff + optional + table
    return result + bytes(headers - len(result)) + body


@dataclass
class Program:
    """What is needed of a program file, with its addresses changed"""
    e32: bytes
    sections: list      # (Section, data)
    size: int


def load_program(data, old_e32, base, room):
    """Read a DLL or EXE file and move it to the address base"""
    try:
        return read_program(data, old_e32, base, room)
    except (struct.error, IndexError) as error:
        raise NkError("The file is incomplete") from error


def read_program(data, old_e32, base, room):
    if data[:2] != b"MZ":
        raise NkError("Not a program file")
    pe, = struct.unpack_from("<I", data, 0x3c)
    signature, machine, count, stamp, _, _, optional_size, flags = \
        struct.unpack_from("<4sHHIIIHH", data, pe)
    if signature != b"PE\0\0":
        raise NkError("Not a program file")
    if machine not in ARM:
        raise NkError("Not for ARM")
    old_flags, = struct.unpack_from("<H", old_e32, 2)
    if (flags ^ old_flags) & 0x2000:
        raise NkError("A DLL cannot replace a program" if flags & 0x2000 else
                      "A program cannot replace a DLL")
    o = pe + 24
    magic, = struct.unpack_from("<H", data, o)
    if magic != 0x10b:
        raise NkError("Not for ARM")
    entry, = struct.unpack_from("<I", data, o + 16)
    linked, alignment = struct.unpack_from("<2I", data, o + 28)
    major, minor = struct.unpack_from("<2H", data, o + 48)
    size, = struct.unpack_from("<I", data, o + 56)
    subsystem, = struct.unpack_from("<H", data, o + 68)
    stack, = struct.unpack_from("<I", data, o + 72)
    known, = struct.unpack_from("<I", data, o + 92)
    directories = [struct.unpack_from("<2I", data, o + 96 + 8 * i)
                   if i < known else (0, 0) for i in range(16)]
    if alignment < PAGE:
        raise NkError("Its sections are not in pages of their own")
    if size > room:
        raise NkError(f"Too big: needs {size_text(size)} of address space, "
                      f"there are {size_text(room)}")
    if size > 64 * 1024 ** 2:
        raise NkError("The file is damaged")
    memory = bytearray(size)
    found = []
    for i in range(count):
        _, virtual, rva, stored, offset, _, _, _, _, look = \
            struct.unpack_from("<8s6I2HI", data, o + optional_size + 40 * i)
        virtual = virtual or stored
        stored = min(stored, virtual) if offset else 0
        if rva + virtual > size or offset + stored > len(data) or rva % PAGE:
            raise NkError("The file is incomplete")
        memory[rva:rva + stored] = data[offset:offset + stored]
        found.append((rva, virtual, stored, look))
    place, length = directories[RELOCATIONS]
    if base != linked:
        if not length:
            raise NkError("Has no relocation data. Link it without /FIXED")
        relocate(memory, place, length, base - linked)
    sections = []
    for rva, virtual, stored, look in found:
        if base != linked and rva == place:
            continue            # not needed any more
        contents = bytes(memory[rva:rva + stored])
        if not look & SECTION_WRITABLE:
            # Used in place, page by page
            contents += bytes(-len(contents) % PAGE)
        sections.append((Section(virtual, rva, len(contents), 0, base + rva,
                                 look & ~SECTION_COMPRESSED), contents))
    units = directories[:9]
    units[SECURITY] = units[DEBUG] = (0, 0)
    if base != linked:
        units[RELOCATIONS] = (0, 0)
    e32 = struct.pack("<HHIIHHIIIII", len(sections), old_flags, entry, base,
                      major, minor, stack, size, *directories[14], stamp)
    e32 += b"".join(struct.pack("<2I", *u) for u in units)
    e32 += struct.pack("<HH", subsystem, 0)
    return Program(e32, sections, len(data))


def relocate(memory, place, length, change):
    end = place + length
    while place + 8 <= end:
        page, size = struct.unpack_from("<2I", memory, place)
        if size < 8:
            break
        for (item,) in struct.iter_unpack("<H", memory[place + 8:
                                                       place + size]):
            kind, at = item >> 12, page + (item & 0xfff)
            if kind == 3:
                value, = struct.unpack_from("<I", memory, at)
                struct.pack_into("<I", memory, at,
                                 value + change & 0xffffffff)
            elif kind == 5:
                move_wide_arm(memory, at, change)
            elif kind == 7:
                move_wide_thumb(memory, at, change)
            elif kind:
                raise NkError(f"Has relocation data of the type {kind}, "
                              "which is not supported")
        place += size


def move_wide_arm(memory, at, change):
    """An address in a pair of the instructions MOVW and MOVT"""
    pair = list(struct.unpack_from("<2I", memory, at))
    value = 0
    for i, word in enumerate(pair):
        value |= (word >> 4 & 0xf000 | word & 0xfff) << 16 * i
    value = value + change & 0xffffffff
    for i, word in enumerate(pair):
        half = value >> 16 * i & 0xffff
        pair[i] = word & ~0xf0fff | (half & 0xf000) << 4 | half & 0xfff
    struct.pack_into("<2I", memory, at, *pair)


def move_wide_thumb(memory, at, change):
    halves = list(struct.unpack_from("<4H", memory, at))
    value = 0
    for i in range(2):
        a, b = halves[2 * i:2 * i + 2]
        value |= ((a & 15) << 12 | (a >> 10 & 1) << 11 | (b >> 12 & 7) << 8 |
                  b & 255) << 16 * i
    value = value + change & 0xffffffff
    for i in range(2):
        a, b = halves[2 * i:2 * i + 2]
        half = value >> 16 * i & 0xffff
        halves[2 * i] = a & ~0x40f | half >> 12 | (half >> 11 & 1) << 10
        halves[2 * i + 1] = b & ~0x70ff | (half >> 8 & 7) << 12 | half & 255
    struct.pack_into("<4H", memory, at, *halves)


# Replacing

def check(nk, entry, data):
    """Raises NkError if the data cannot replace what is in the image"""
    if not entry.module:
        return None
    if entry.name.lower() in FIXED:
        raise NkError("Part of the kernel, cannot be replaced")
    _, base, _ = nk.placement(entry)
    return load_program(data, nk.e32(entry), base, nk.room(entry))


def patch(nk, replacements):
    """Return the changes [(address, bytes)] for a list of (entry, data). What
    is new comes after the end of the image."""
    changes, new = [], bytearray()
    start = nk.last + PAGE - 1 & ~(PAGE - 1)

    def add(data, alignment):
        new.extend(bytes(-len(new) % alignment))
        place = start + len(new)
        new.extend(data)
        return place

    for entry, data in replacements:
        program = check(nk, entry, data)
        attributes = entry.attributes & ~COMPRESSED_FILE
        changes.append((entry.place, struct.pack("<I", attributes)))
        if not program:
            place = add(data, PAGE)
            changes += [
                (entry.place + 12, struct.pack("<2I", len(data), len(data))),
                (entry.place + 24, struct.pack("<I", place))]
            continue
        table = b""
        for section, contents in program.sections:
            place = add(contents, PAGE) if contents else 0
            table += struct.pack("<6I", section.size, section.rva,
                                 section.stored, place, section.address,
                                 section.flags)
        e32 = add(program.e32, 4)
        o32 = add(table, 4)
        changes += [(entry.place + 12, struct.pack("<I", program.size)),
                    (entry.place + 20, struct.pack("<2I", e32, o32))]
    if new:
        end = start + len(new)
        if end > nk.ram:
            raise NkError("The files are too big: there are "
                          f"{size_text(nk.ram - start)} for them")
        changes += [(nk.toc + PHYSICAL_LAST, struct.pack("<I", end)),
                    (nk.last, bytes(start - nk.last) + bytes(new))]
    return changes


def build(nk, changes, output):
    """Write the slots that differ from the image to a file. Return the extents
    of the whole new image, and its size as the bootloader wants it"""
    end = max([nk.end, *(a + len(d) for a, d in changes)])
    if nk.raw:
        data = bytearray(nk.raw)
        data += bytes(end - nk.end)
        for address, new in changes:
            data[address - BASE:address - BASE + len(new)] = new
        pieces = [data]
    else:
        pieces = []
        for index, (offset, start, size) in enumerate(nk.slots):
            stop = end if index == len(nk.slots) - 1 else start + size
            inside = [(a, d) for a, d in changes
                      if a < stop and a + len(d) > start]
            if not inside:
                pieces.append(offset)
                continue
            data = bytearray(nk.slot(index)) + bytes(stop - start - size)
            for address, new in inside:
                first, last = max(address, start), min(address + len(new),
                                                       stop)
                data[first - start:last - start] = new[first - address:
                                                       last - address]
            pieces.append(data)
    extents, written, count, stored = [], 0, 0, 0
    with open(output, "wb") as f:
        for piece in pieces:
            if isinstance(piece, int):
                stored, = struct.unpack("<I", nk.at(piece + 8, 4))
                count += 1
                if nk.offset + piece + SLOT <= nk.source.size:
                    extents += nk.source.part(nk.offset + piece, SLOT)
                    continue
                # A file can end with the data of the last slot
                slot = nk.at(piece, SLOT)
                f.write(slot + bytes(SLOT - len(slot)))
                extents.append(Extent(str(output), written, SLOT))
                written += SLOT
                continue
            for i in range(0, len(piece), SLOT_DATA):
                slot = make_slot(bytes(piece[i:i + SLOT_DATA]))
                stored, = struct.unpack_from("<I", slot, 8)
                f.write(slot)
                extents.append(Extent(str(output), written, SLOT))
                written += SLOT
                count += 1
    if count > MOST_SLOTS:
        raise NkError("The image is too big for the bootloader")
    if sum(e.bytes for e in extents) != count * SLOT:
        raise NkError("The image is incomplete")
    return extents, (count - 1) * SLOT + (stored + 3 & ~3)
