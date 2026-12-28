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


def read(session, address, size, physical, core, done):
    """done([(address, bytes or None, reason)], error), in order. Virtual
    addresses are those of what the core is doing at this moment."""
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
        def translated(text, error):
            found = re.match(r"gpa: 0x([0-9a-f]+)", text or "")
            if found:
                check(int(found[1], 16))
            else:
                finished(error)

        def check(place):
            def checked(text, error):
                if "Host virtual address" in (text or ""):
                    session.monitor(f"xp /{piece[1]}xb {place:#x}", arrived)
                else:
                    piece[3] = NOT_MEMORY
                    finished(error)

            session.monitor(f"gpa2hva {place:#x}", checked)

        def arrived(text, error):
            # Each line starts with its address, as in 0000000040000000: 0x12
            data = bytes(int(b, 16) for line in (text or "").splitlines()
                         for b in BYTE.findall(line.partition(":")[2]))
            if len(data) == piece[1]:
                piece[2:] = data, ""
            finished(error)

        if physical:
            check(piece[0])
        else:
            session.monitor(f"gva2gpa {piece[0]:#x}", translated, core)

    for piece in pieces:
        start(piece)
