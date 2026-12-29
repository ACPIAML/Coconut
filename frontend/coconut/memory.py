"""Reads the memory and registers of a running machine.

QEMU's text commands do this without stopping the IHU. Reading a device can
change it, so every page is only read after QEMU has said that it is memory.
"""
import re
import struct

PAGE = 0x1000
NOT_MAPPED, NOT_MEMORY = "Not mapped", "Not memory"
REGISTER = re.compile(r"\b(R\d\d|PSR)=([0-9a-f]{8})\b")
NAMES = {"R13": "SP", "R14": "LR", "R15": "PC"}
BYTE = re.compile(r"\b0x([0-9a-f]{2})\b")
WORD = re.compile(r"\b0x([0-9a-f]{8})\b")
OWN_MEMORY = 0x80000000         # The kernel is the same for all processes

# Name: size in bytes, struct format or None for text
TYPES = {"8 bits": (1, "<B"), "16 bits": (2, "<H"), "32 bits": (4, "<I"),
         "32 bits, signed": (4, "<i"), "Float": (4, "<f"),
         "Text": (64, None)}


def parse_address(text):
    """Hexadecimal, with or without 0x. None if it is something else"""
    text = text.strip().replace("_", "").replace(" ", "")
    if not re.fullmatch(r"(0[xX])?[0-9a-fA-F]{1,10}", text):
        return None
    return int(text, 16)


def show_value(data, kind):
    size, layout = TYPES[kind]
    if not layout:
        text = data[:len(data) & ~1].decode("utf-16-le", "replace")
        text = text.partition("\0")[0]
        return "“" + "".join(c if c.isprintable() else "·"
                             for c in text) + "”"
    value, = struct.unpack(layout, data[:size])
    return f"{value:.6g}" if kind == "Float" else \
        f"{value}  (0x{value & (1 << size * 8) - 1:0{size * 2}X})"


def read_registers(session, core, done):
    """done({name: value}, error)"""
    def answered(text, error):
        found = {NAMES.get(name, name.replace("R0", "R")): int(value, 16)
                 for name, value in REGISTER.findall(text or "")}
        done(found, error)

    session.monitor("info registers", answered, core)


def translate(session, address, core, done, table=None):
    """done(physical address or None, error). Virtual addresses are those of
    what the core is doing at this moment, or of the process whose page table
    is at the physical address table"""
    def translated(text, error):
        found = re.match(r"gpa: 0x([0-9a-f]+)", text or "")
        done(int(found[1], 16) if found else None, error)

    def entry(place, then):
        def arrived(text, error):
            found = WORD.search((text or "").partition(":")[2])
            if found:
                then(int(found[1], 16))
            else:
                done(None, error)
        session.monitor(f"xp /1xw {place:#x}", arrived)

    def first(value):
        if value & 3 == 2:                      # 1 MB
            done(value & 0xfff00000 | address & 0xfffff, None)
        elif value & 3 == 1:
            entry((value & 0xfffffc00) + (address >> 12 & 0xff) * 4, second)
        else:
            done(None, None)

    def second(value):
        if value & 2:                           # 4 KB
            done(value & 0xfffff000 | address & 0xfff, None)
        elif value & 1:                         # 64 KB
            done(value & 0xffff0000 | address & 0xffff, None)
        else:
            done(None, None)

    if table is not None and address < OWN_MEMORY:
        entry(table + (address >> 20) * 4, first)
    else:
        session.monitor(f"gva2gpa {address:#x}", translated, core)


def read_known(session, place, size, done):
    """done(bytes or None, error), for a physical address that is known to be
    memory"""
    whole = not (place | size) & 3      # Words are fewer to write and read
    pattern, width = (WORD, 4) if whole else (BYTE, 1)

    def arrived(text, error):
        # Each line starts with its address, as in 0000000040000000: 0x12
        data = b"".join(int(value, 16).to_bytes(width, "little")
                        for line in (text or "").splitlines()
                        for value in pattern.findall(line.partition(":")[2]))
        done(data if len(data) == size else None, error)

    session.monitor(f"xp /{size // width}x{'w' if whole else 'b'} "
                    f"{place:#x}", arrived)


def read(session, address, size, physical, core, done, table=None):
    """done([(address, bytes or None, reason)], error), in order. See
    translate() for what virtual addresses mean"""
    end = min(address + size, 1 << (40 if physical else 32))
    pieces = []
    while address < end:
        stop = min(end, (address // PAGE + 1) * PAGE)
        pieces.append([address, stop - address, None, NOT_MAPPED])
        address = stop
    if not pieces:
        done([], None)
        return
    open_pieces, problem = [len(pieces)], [None]

    def finished(error=None):
        problem[0] = problem[0] or error
        open_pieces[0] -= 1
        if not open_pieces[0]:
            done([(a, data, reason) for a, _, data, reason in pieces],
                 problem[0])

    def start(piece):
        def translated(place, error):
            if place is None:
                finished(error)
            else:
                check(place)

        def check(place):
            def checked(text, error):
                if "Host virtual address" in (text or ""):
                    read_known(session, place, piece[1], arrived)
                else:
                    piece[3] = NOT_MEMORY
                    finished(error)

            session.monitor(f"gpa2hva {place:#x}", checked)

        def arrived(data, error):
            if data:
                piece[2:] = data, ""
            finished(error)

        if physical:
            check(piece[0])
        else:
            translate(session, piece[0], core, translated, table)

    for piece in pieces:
        start(piece)


def run(work, ask, done):
    """Runs a generator that yields (address, size) and gets the bytes, or None
    where there are none. ask(address, size, reply) reads, and done(result) is
    called at the end with what the generator returns"""
    answers, working = [None], False

    def arrived(answer):
        answers.append(answer)
        # Some answers come before ask() returns: the loop takes those
        if not working:
            go_on()

    def go_on():
        nonlocal working
        working = True
        try:
            while answers:
                ask(*work.send(answers.pop()), arrived)
            return
        except StopIteration as end:
            result = end.value
        finally:
            working = False
        done(result)

    go_on()


class Space:
    """The memory that a program sees, for as long as the IHU stands still.
    Whatever is read is kept"""

    def __init__(self, session, core, table=None):
        self.session, self.core, self.table = session, core, table
        self.pages = {}

    def ask(self, address, size, reply):
        first = address & ~(PAGE - 1)
        end = min(address + size, 1 << 32)
        missing = [p for p in range(first, end, PAGE) if p not in self.pages]

        def finish():
            pages = [self.pages[p] for p in range(first, end, PAGE)]
            reply(b"".join(pages)[address - first:end - first]
                  if pages and None not in pages else None)

        def arrived(pieces, _):
            for piece in pieces:
                self.pages[piece[0]] = piece[1]
            for page in missing:
                self.pages.setdefault(page, None)
            finish()

        if missing:
            read(self.session, missing[0], missing[-1] + PAGE - missing[0],
                 False, self.core, arrived, self.table)
        else:
            finish()
