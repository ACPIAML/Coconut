"""ARM instructions: as text, and what they do to the stack.

The text covers what compilers write for the ARMv7 programs of Windows CE. What
it does not know is shown as a number. Thumb is not covered.
"""
import struct

REGISTERS = [f"r{i}" for i in range(13)] + ["sp", "lr", "pc"]
SP, LR, PC = 13, 14, 15
CONDITIONS = ["eq", "ne", "cs", "cc", "mi", "pl", "vs", "vc", "hi", "ls", "ge",
              "lt", "gt", "le", ""]
SHIFTS = ["lsl", "lsr", "asr", "ror"]
DATA = ["and", "eor", "sub", "rsb", "add", "adc", "sbc", "rsc", "tst", "teq",
        "cmp", "cmn", "orr", "mov", "bic", "mvn"]
WORD = 0xffffffff


def bits(word, low, count):
    return word >> low & (1 << count) - 1


def rotated(word):
    """The immediate operand of a data instruction"""
    value, by = word & 0xff, bits(word, 8, 4) * 2
    return (value >> by | value << 32 - by) & WORD


def number(value):
    return f"#{value}" if value < 10 else f"#0x{value:x}"


def register_list(mask):
    return [i for i in range(16) if mask >> i & 1]


def list_text(mask):
    parts, i = [], 0
    while i < 16:
        if mask >> i & 1:
            last = i
            while last < 12 and mask >> last + 1 & 1:
                last += 1
            parts.append(REGISTERS[i] if last == i else
                         f"{REGISTERS[i]}-{REGISTERS[last]}" if last > i + 1
                         else f"{REGISTERS[i]}, {REGISTERS[last]}")
            i = last
        i += 1
    return "{" + ", ".join(parts) + "}"


def shifted(word):
    """The register operand of a data instruction, with its shift"""
    name, kind = REGISTERS[word & 15], bits(word, 5, 2)
    if word & 0x10:
        return f"{name}, {SHIFTS[kind]} {REGISTERS[bits(word, 8, 4)]}"
    by = bits(word, 7, 5)
    if not by:
        return name if not kind else f"{name}, rrx" if kind == 3 else \
            f"{name}, {SHIFTS[kind]} #32"
    return f"{name}, {SHIFTS[kind]} #{by}"


def branch_target(word, address):
    """Where b, bl or blx with a fixed target goes, or None"""
    if word >> 25 & 7 != 5:
        return None
    offset = (word & 0xffffff ^ 0x800000) - 0x800000
    half = word >> 23 & 2 if word >> 28 == 15 else 0
    return address + 8 + offset * 4 + half & WORD


def literal(word, address):
    """The address of the constant that ldr loads, or None"""
    if word >> 28 != 15 and word & 0x0f7f0000 == 0x051f0000:
        offset = word & 0xfff
        return address + 8 + (offset if word >> 23 & 1 else -offset) & WORD
    return None


def is_call(word):
    if word >> 28 == 15:
        return word >> 25 == 0x7d
    return word >> 24 & 15 == 11 or word & 0x0ffffff0 == 0x012fff30


def indexed(word, offset, base=None):
    """An address, with its offset before or after"""
    base = base or REGISTERS[bits(word, 16, 4)]
    if not word >> 24 & 1:
        return f"[{base}], {offset}"
    inside = f"[{base}, {offset}]" if offset not in ("#0", "#-0") else \
        f"[{base}]"
    return inside + "!" * (word >> 21 & 1)


def signed_offset(word, value):
    return "#" + "-" * (not word >> 23 & 1) + number(value)[1:]


def text(word, address):
    """An instruction as (name, operands)"""
    condition = word >> 28
    found = (special(word, address) if condition == 15 else
             ordinary(word, address, CONDITIONS[condition]))
    return found or (".word", f"0x{word:08x}")


def special(word, address):
    if word >> 25 == 0x7d:
        return "blx", f"0x{branch_target(word, address):x}"
    if word & 0xfffffff0 == 0xf57ff050:
        return "dmb", ""
    if word & 0xfffffff0 == 0xf57ff040:
        return "dsb", ""
    if word & 0xfffffff0 == 0xf57ff060:
        return "isb", ""
    if word == 0xf57ff01f:
        return "clrex", ""
    if word & 0xfd70f000 == 0xf550f000 and not word >> 25 & 1:
        return "pld", indexed(word & ~(1 << 21), signed_offset(
            word, word & 0xfff))
    if word & 0xfff1fe20 == 0xf1000000:
        name = {2: "cpsie", 3: "cpsid"}.get(bits(word, 18, 2), "cps")
        flags = "".join(c for c, i in (("a", 8), ("i", 7), ("f", 6))
                        if word >> i & 1)
        mode = f"#{word & 31}" if word >> 17 & 1 else ""
        return name, ", ".join(filter(None, (flags, mode)))
    return None


def ordinary(word, address, c):
    kind = bits(word, 25, 3)
    d, n, m = (REGISTERS[bits(word, i, 4)] for i in (12, 16, 0))
    s = REGISTERS[bits(word, 8, 4)]
    if kind == 5:
        return ("bl" if word >> 24 & 1 else "b") + c, \
            f"0x{branch_target(word, address):x}"
    if kind == 4:
        return block(word, n, c)
    if kind == 6 or kind == 7:
        if kind == 7 and word >> 24 & 1:
            return "svc" + c, number(word & 0xffffff)
        return coprocessor(word, d, n, c)
    if kind == 2 or kind == 3 and not word & 0x10:
        name = ("ldr" if word >> 20 & 1 else "str") + "b" * (word >> 22 & 1)
        if not word >> 24 & 1 and word >> 21 & 1:
            name += "t"
        offset = signed_offset(word, word & 0xfff) if kind == 2 else \
            "-" * (not word >> 23 & 1) + shifted(word)
        if name == "str" and word & 0x0fff0fff == 0x052d0004:
            return "push" + c, "{" + d + "}"
        if name == "ldr" and word & 0x0fff0fff == 0x049d0004:
            return "pop" + c, "{" + d + "}"
        return name + c, f"{d}, {indexed(word, offset)}"
    if kind == 3:
        return media(word, d, n, m, s, c)
    operation, flags = bits(word, 21, 4), word >> 20 & 1
    if kind == 0 and word & 0x90 == 0x90:
        return multiply(word, d, n, m, s, c)
    if 8 <= operation < 12 and not flags:
        return miscellaneous(word, d, n, m, s, c)
    operand = number(rotated(word)) if kind else shifted(word)
    name = DATA[operation]
    if operation in (13, 15):
        if operation == 13 and not kind and ", " in operand:
            m, shift = operand.split(", ")
            if shift == "rrx":
                return "rrx" + "s" * flags + c, f"{d}, {m}"
            shift, by = shift.split()
            return shift + "s" * flags + c, f"{d}, {m}, {by}"
        return name + "s" * flags + c, f"{d}, {operand}"
    if 8 <= operation < 12:
        return name + c, f"{n}, {operand}"
    return name + "s" * flags + c, f"{d}, {n}, {operand}"


def block(word, n, c):
    load, back = word >> 20 & 1, word >> 21 & 1
    mask = word & 0xffff
    if n == "sp" and back and mask & mask - 1:
        if load and bits(word, 23, 2) == 1:
            return "pop" + c, list_text(mask)
        if not load and bits(word, 23, 2) == 2:
            return "push" + c, list_text(mask)
    way = ["da", "", "db", "ib"][bits(word, 23, 2)]
    return ("ldm" if load else "stm") + way + c, \
        f"{n}{'!' * back}, {list_text(mask)}{'^' * (word >> 22 & 1)}"


def multiply(word, d, n, m, s, c):
    """Also what else has these bits set: exclusive and short accesses"""
    if word >> 5 & 3:
        load, kind = word >> 20 & 1, bits(word, 5, 2)
        name = ["", "ldrh", "ldrsb", "ldrsh"][kind] if load else \
            ["", "strh", "ldrd", "strd"][kind]
        value = bits(word, 8, 4) << 4 | word & 15
        offset = signed_offset(word, value) if word >> 22 & 1 else \
            "-" * (not word >> 23 & 1) + m
        if name in ("ldrd", "strd"):
            d += ", " + REGISTERS[bits(word, 12, 4) + 1 & 15]
        return name + c, f"{d}, {indexed(word, offset)}"
    operation = bits(word, 20, 5)
    flags = "s" * (operation & 1)
    # In these, the places of the registers are others
    if operation >> 1 == 0:
        return "mul" + flags + c, f"{n}, {m}, {s}"
    if operation >> 1 == 1:
        return "mla" + flags + c, f"{n}, {m}, {s}, {d}"
    if operation in (4, 6):
        return ("umaal" if operation == 4 else "mls") + c, (
            f"{d}, {n}, {m}, {s}" if operation == 4 else
            f"{n}, {m}, {s}, {d}")
    if 8 <= operation < 16:
        name = ["umull", "umlal", "smull", "smlal"][operation - 8 >> 1]
        return name + flags + c, f"{d}, {n}, {m}, {s}"
    if operation in (16, 20):
        return "swp" + "b" * (operation == 20) + c, f"{d}, {m}, [{n}]"
    if operation >= 24 and bits(word, 8, 4) == 15:
        size = ["", "d", "b", "h"][operation - 24 >> 1]
        if operation & 1:
            pair = ", " + REGISTERS[bits(word, 12, 4) + 1 & 15]
            return f"ldrex{size}{c}", f"{d}{pair * (size == 'd')}, [{n}]"
        pair = ", " + REGISTERS[(word & 15) + 1 & 15]
        return f"strex{size}{c}", f"{d}, {m}{pair * (size == 'd')}, [{n}]"
    return None


def miscellaneous(word, d, n, m, s, c):
    operation = bits(word, 21, 2)
    if word >> 25 & 1:
        if operation in (0, 2):
            value = bits(word, 16, 4) << 12 | word & 0xfff
            return ("movt" if operation else "movw") + c, f"{d}, " + \
                number(value)
        if word & 0x0fffff00 == 0x0320f000:
            hint = ["nop", "yield", "wfe", "wfi", "sev"]
            return (hint[word & 0xff] + c, "") if word & 0xff < 5 else None
        return "msr" + c, status(word) + ", " + number(rotated(word))
    what = bits(word, 4, 4)
    if what == 0:
        if operation & 1:
            return "msr" + c, f"{status(word)}, {m}"
        return "mrs" + c, f"{d}, {'spsr' if operation & 2 else 'apsr'}"
    if what == 1:
        return (("bx" + c, m) if operation == 1 else
                ("clz" + c, f"{d}, {m}") if operation == 3 else None)
    if what == 3 and operation == 1:
        return "blx" + c, m
    if what == 7 and operation == 1:
        return "bkpt", number(bits(word, 8, 12) << 4 | word & 15)
    if what & 9 == 8:
        x, y = "bt"[what >> 1 & 1], "bt"[what >> 2 & 1]
        if operation == 0:
            return f"smla{x}{y}{c}", f"{n}, {m}, {s}, {d}"
        if operation == 1:
            return (f"smulw{y}{c}", f"{n}, {m}, {s}") if what & 2 else \
                (f"smlaw{y}{c}", f"{n}, {m}, {s}, {d}")
        if operation == 2:
            return f"smlal{x}{y}{c}", f"{d}, {n}, {m}, {s}"
        return f"smul{x}{y}{c}", f"{n}, {m}, {s}"
    return None


def status(word):
    fields = "".join(f for f, i in (("f", 19), ("s", 18), ("x", 17), ("c", 16))
                     if word >> i & 1)
    return ("spsr_" if word >> 22 & 1 else "cpsr_") + fields


def media(word, d, n, m, s, c):
    operation, what = bits(word, 20, 5), bits(word, 5, 3)
    if operation >= 0x18:
        low, high = bits(word, 7, 5), bits(word, 16, 5)
        if operation >> 1 in (0xd, 0xf) and what & 3 == 2:
            return ("ubfx" if operation >> 1 == 0xf else "sbfx") + c, \
                f"{d}, {m}, #{low}, #{high + 1}"
        if operation >> 1 == 0xe and what & 3 == 0 and high >= low:
            size = f"#{low}, #{high - low + 1}"
            return ("bfc" + c, f"{d}, {size}") if word & 15 == 15 else \
                ("bfi" + c, f"{d}, {m}, {size}")
        return None
    if operation in (0x11, 0x13) and what == 0 and d == "pc":
        return ("sdiv" if operation == 0x11 else "udiv") + c, \
            f"{n}, {m}, {s}"
    if operation == 0x15 and what & 6 == 0:
        name = "smm" + ("ul" if d == "pc" else "la") + "r" * (what & 1)
        return name + c, f"{n}, {m}, {s}" + f", {d}" * (d != "pc")
    if bits(operation, 3, 2) == 1:
        if what == 3:
            name = {0: "sxtb16", 2: "sxtb", 3: "sxth", 4: "uxtb16", 6: "uxtb",
                    7: "uxth"}.get(operation & 7)
            by = bits(word, 10, 2) * 8
            turn = f", ror #{by}" if by else ""
            if name and n != "pc":
                return f"{name[:3]}a{name[3:]}{c}", f"{d}, {n}, {m}{turn}"
            return name and (name + c, f"{d}, {m}{turn}")
        if what & 1 == 0 and operation & 7 == 0:
            by = bits(word, 7, 5)
            name = "pkhtb" if what & 2 else "pkhbt"
            shift = SHIFTS[2 if what & 2 else 0]
            return name + c, f"{d}, {n}, {m}" + (f", {shift} #{by}"
                                                 if by else "")
        name = {(3, 1): "rev", (3, 5): "rev16", (7, 1): "rbit",
                (7, 5): "revsh"}.get((operation & 7, what))
        if name:
            return name + c, f"{d}, {m}"
        if what & 1 == 0 and operation & 2:
            limit = bits(word, 16, 5) + (not operation & 4)
            by, right = bits(word, 7, 5), what & 2
            turn = f", {'asr' if right else 'lsl'} #{by or 32}" \
                if by or right else ""
            return ("usat" if operation & 4 else "ssat") + c, \
                f"{d}, #{limit}, {m}{turn}"
    return None


def float_register(word, low, extra, double):
    value = bits(word, low, 4)
    return f"d{value | (word >> extra & 1) << 4}" if double else \
        f"s{value << 1 | word >> extra & 1}"


def coprocessor(word, d, n, c):
    unit = bits(word, 8, 4)
    if unit in (10, 11):
        return floating(word, d, n, c)
    if bits(word, 24, 4) != 14 or not word & 0x10:
        return None
    return ("mrc" if word >> 20 & 1 else "mcr") + c, (
        f"p{unit}, #{bits(word, 21, 3)}, {d}, c{bits(word, 16, 4)}, "
        f"c{word & 15}, #{bits(word, 5, 3)}")


def floating(word, d, n, c):
    double, load = word >> 8 & 1, word >> 20 & 1
    size = ".f64" if double else ".f32"
    fd = float_register(word, 12, 22, double)
    fn = float_register(word, 16, 7, double)
    fm = float_register(word, 0, 5, double)
    if bits(word, 25, 3) == 6:
        way, back = bits(word, 23, 2), word >> 21 & 1
        if way >= 2 and not back:
            return ("vldr" if load else "vstr") + c, f"{fd}, " + indexed(
                word, signed_offset(word, (word & 0xff) * 4))
        count = (word & 0xff) >> double
        if not way or not count:
            if not way and bits(word, 21, 2) == 2:
                other = REGISTERS[bits(word, 16, 4)]
                pair = fm if double else \
                    f"{fm}, s{int(fm[1:]) + 1}"
                parts = (d, other, pair) if load else (pair, d, other)
                return "vmov" + c, ", ".join(parts)
            return None
        last = f"{fd[0]}{int(fd[1:]) + count - 1}"
        group = "{" + (fd if count == 1 else f"{fd}-{last}") + "}"
        if n == "sp" and back and way == (1 if load else 2):
            return ("vpop" if load else "vpush") + c, group
        return ("vldm" if load else "vstm") + ("db" if way == 2 else "ia") + \
            c, f"{n}{'!' * back}, {group}"
    if word & 0x10:
        if bits(word, 21, 3) == 7 and not double:
            name = {0: "fpsid", 1: "fpscr", 8: "fpexc"}.get(
                bits(word, 16, 4), "?")
            if load:
                return "vmrs" + c, \
                    f"{'apsr_nzcv' if d == 'pc' else d}, {name}"
            return "vmsr" + c, f"{name}, {d}"
        if not bits(word, 21, 3) and not double:
            return "vmov" + c, f"{d}, {fn}" if load else f"{fn}, {d}"
        if double and not bits(word, 22, 2) and not bits(word, 5, 2):
            part = f"d{int(fn[1:])}[{word >> 21 & 1}]"
            return "vmov.32" + c, f"{d}, {part}" if load else f"{part}, {d}"
        return None
    operation = word >> 23 & 1, bits(word, 20, 2), word >> 6 & 1
    name = {(0, 0, 0): "vmla", (0, 0, 1): "vmls", (0, 1, 0): "vnmls",
            (0, 1, 1): "vnmla", (0, 2, 0): "vmul", (0, 2, 1): "vnmul",
            (0, 3, 0): "vadd", (0, 3, 1): "vsub", (1, 0, 0): "vdiv",
            (1, 1, 0): "vfnms", (1, 1, 1): "vfnma", (1, 2, 0): "vfma",
            (1, 2, 1): "vfms"}.get(operation)
    if name:
        return name + c + size, f"{fd}, {fn}, {fm}"
    if operation[:2] != (1, 3):
        return None
    if not word >> 6 & 1:
        value = bits(word, 16, 4) << 4 | word & 15
        power = (value >> 4 & 3) - 3 if value & 0x40 else (value >> 4 & 3) + 1
        found = (16 + (value & 15)) / 16 * 2.0 ** power
        return "vmov" + c + size, f"{fd}, #{'-' * (value >> 7)}{found:g}"
    what, high = bits(word, 16, 4), word >> 7 & 1
    if what < 2:
        name = [["vmov", "vabs"], ["vneg", "vsqrt"]][what][high]
        return name + c + size, f"{fd}, {fm}"
    if what in (4, 5):
        return "vcmp" + "e" * high + c + size, \
            f"{fd}, {fm if what == 4 else '#0'}"
    if what == 7 and high:
        other = float_register(word, 12, 22, not double)
        sizes = ".f32.f64" if double else ".f64.f32"
        return "vcvt" + c + sizes, f"{other}, {fm}"
    if what == 8:
        whole = float_register(word, 0, 5, False)
        return "vcvt" + c + size + (".s32" if high else ".u32"), \
            f"{fd}, {whole}"
    if what in (12, 13):
        whole = float_register(word, 12, 22, False)
        return "vcvt" + "r" * (not high) + c + \
            (".s32" if what == 13 else ".u32") + size, f"{whole}, {fm}"
    return None


# The stack. Compilers build it up at the start of a function, in ways that can
# be undone one instruction at a time, last one first

class Lost(Exception):
    """This is no code that the stack can be followed through"""


def words_of(data):
    return struct.unpack(f"<{len(data) // 4}I", data[:len(data) & ~3])


def load(address):
    data = yield address, 4
    if not data:
        raise Lost("the stack cannot be read")
    return struct.unpack("<I", data)[0]


def block_size(word):
    """The bytes that vpush, vpop and the like move the pointer by"""
    return (word & 0xff & ~1 if word >> 8 & 1 else word & 0xff) * 4


def undo(code, i, start, regs):
    """Take back what the instruction code[i] did to regs. The function is a
    generator: it yields (address, size) and gets the bytes"""
    word = code[i]
    if word >> 28 != 14:
        return
    if word & 0x0fff0000 == 0x092d0000:                 # push
        found = register_list(word & 0xffff)
        old = regs[SP] + len(found) * 4
        for place, r in enumerate(found):
            if r != SP:
                regs[r] = yield from load(regs[SP] + place * 4)
        regs[SP] = old
    elif word & 0x0fff0000 == 0x052d0000:               # str r, [sp, #-n]!
        r = bits(word, 12, 4)
        regs[r] = yield from load(regs[SP])
        regs[SP] += word & 0xfff
    elif word & 0x0fbf0e00 == 0x0d2d0a00:               # vpush
        regs[SP] += block_size(word)
    elif word & 0x0ffff000 == 0x024dd000:               # sub sp, sp, #n
        regs[SP] += rotated(word)
    elif word & 0x0ffff000 == 0x028dd000:               # add sp, sp, #n
        regs[SP] -= rotated(word)
    elif word & 0x0ffffff0 == 0x004dd000:               # sub sp, sp, r
        regs[SP] += yield from constant(code, i, start, word & 15)
    elif word & 0x0fff0fff == 0x01a0000d:               # mov r, sp
        regs[SP] = regs[bits(word, 12, 4)]
    elif word & 0x0fff0000 == 0x028d0000:               # add r, sp, #n
        regs[SP] = regs[bits(word, 12, 4)] - rotated(word)
    elif word & 0x0fff0000 == 0x024d0000:               # sub r, sp, #n
        regs[SP] = regs[bits(word, 12, 4)] + rotated(word)
    regs[SP] &= WORD


def constant(code, i, start, register):
    """What a register was set to before code[i], for large frames"""
    value = 0
    while i:
        i -= 1
        word = code[i]
        if bits(word, 12, 4) != register:
            continue
        place = literal(word, start + i * 4)
        if place is not None:
            return (yield from load(place))
        if word & 0x0fff0000 == 0x03a00000:             # mov r, #n
            return value | rotated(word)
        if word & 0x0ff00000 == 0x03400000:             # movt r, #n
            value = (bits(word, 16, 4) << 12 | word & 0xfff) << 16
        elif word & 0x0ff00000 == 0x03000000:           # movw r, #n
            return value | bits(word, 16, 4) << 12 | word & 0xfff
    raise Lost("the size of a stack frame is not known")


def leave(code, regs):
    """If code is the end of a function, do it and return True. regs are only
    changed then. A generator, see undo()"""
    now, returned = list(regs), False
    for word in code[:12]:
        if word >> 28 != 14:
            return False
        if word & 0x0fff0000 == 0x08bd0000:             # pop
            for r in register_list(word & 0xffff):
                now[r] = yield from load(now[SP])
                now[SP] += 4
                returned |= r == PC
        elif word & 0x0fff0000 == 0x049d0000:           # ldr r, [sp], #n
            now[bits(word, 12, 4)] = yield from load(now[SP])
            now[SP] += word & 0xfff
            returned = bits(word, 12, 4) == PC
        elif word & 0x0f702000 == 0x09102000 or \
                word & 0x0f702000 == 0x08902000:        # ldm r, {.., sp, ..}
            found = register_list(word & 0xffff)
            place = now[bits(word, 16, 4)]
            place -= len(found) * 4 * (word >> 24 & 1)
            for r in found:
                now[r] = yield from load(place & WORD)
                place += 4
            returned = found[-1] == PC
        elif word & 0x0fbf0e00 == 0x0cbd0a00:           # vpop
            now[SP] += block_size(word)
        elif word & 0x0ffff000 == 0x028dd000:           # add sp, sp, #n
            now[SP] += rotated(word)
        elif word & 0x0ff0f000 == 0x0240d000:           # sub sp, r, #n
            now[SP] = now[bits(word, 16, 4)] - rotated(word)
        elif word & 0x0ff0f000 == 0x0280d000:           # add sp, r, #n
            now[SP] = now[bits(word, 16, 4)] + rotated(word)
        elif word & 0x0ffffff0 == 0x01a0d000:           # mov sp, r
            now[SP] = now[word & 15]
        elif word & 0x0ffffff0 == 0x012fff10 or \
                word & 0x0ffffff0 == 0x01a0f000:        # bx r, mov pc, r
            if word & 15 != LR:
                return False
            now[PC], returned = now[LR], True
        else:
            return False
        now[SP] &= WORD
        if returned:
            regs[:] = now
            return True
    return False


def unwind(start, prologue, regs):
    """Turn the registers in a function into those of its caller, where pc is
    the address that it returns to. prologue is the number of instructions at
    its start that build the stack. A generator, see undo()"""
    at = regs[PC] - start >> 2
    if at >= prologue:
        code = yield regs[PC] & ~3, 48
        if code and (yield from leave(words_of(code), regs)):
            return
    done = min(at, prologue)
    if done:
        code = yield start, done * 4
        if not code:
            raise Lost("the code cannot be read")
        code = words_of(code)
        for i in range(done - 1, -1, -1):
            yield from undo(code, i, start, regs)
    regs[PC] = regs[LR]
