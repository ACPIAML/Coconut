"""LZX, which Windows CE compresses the pages of its image with."""
import struct

SMALLEST_MATCH, LENGTHS = 2, 249
WINDOW_SLOTS = 32       # for 64 KiB
EXTRA = [0, 0, 0, 0] + [i // 2 - 1 for i in range(4, 36)] + [17] * 15
START = [0]
for _bits in EXTRA:
    START.append(START[-1] + (1 << _bits))


class Bits:
    """The most significant bit of every 16-bit word is first"""

    def __init__(self, data):
        self.data = data
        self.position = self.value = self.count = 0

    def need(self, count):
        while self.count < count:
            word = 0
            if self.position + 1 < len(self.data):
                word = self.data[self.position] | \
                    self.data[self.position + 1] << 8
            elif self.position > len(self.data) + 8:
                raise ValueError("The data ends too early")
            self.position += 2
            self.value = self.value << 16 | word
            self.count += 16

    def take(self, count):
        if not count:
            return 0
        self.need(count)
        self.count -= count
        result = self.value >> self.count
        self.value &= (1 << self.count) - 1
        return result

    def symbol(self, table):
        bits, entries = table
        self.need(bits)
        length, symbol = entries[self.value >> self.count - bits]
        if not length:
            raise ValueError("Not a code")
        self.count -= length
        self.value &= (1 << self.count) - 1
        return symbol


def make_table(lengths):
    bits = max(lengths) or 1
    entries = []
    for length in range(1, bits + 1):
        for symbol, own in enumerate(lengths):
            if own == length:
                entries += [(length, symbol)] * (1 << bits - length)
    if len(entries) > 1 << bits:
        raise ValueError("Too many codes")
    return bits, entries + [(0, 0)] * ((1 << bits) - len(entries))


def read_lengths(bits, lengths, first, last):
    table = make_table([bits.take(4) for _ in range(20)])
    while first < last:
        symbol = bits.symbol(table)
        if symbol == 17:
            count, value = bits.take(4) + 4, 0
        elif symbol == 18:
            count, value = bits.take(5) + 20, 0
        elif symbol == 19:
            count = bits.take(1) + 4
            value = (lengths[first] - bits.symbol(table)) % 17
        else:
            count, value = 1, (lengths[first] - symbol) % 17
        count = min(count, last - first)
        lengths[first:first + count] = [value] * count
        first += count


def unpack(data, size):
    bits = Bits(data)
    out = bytearray()
    translate = bits.take(32) if bits.take(1) else 0
    main = [0] * (256 + 8 * WINDOW_SLOTS)
    length_codes = [0] * LENGTHS
    recent = [1, 1, 1]
    while len(out) < size:
        kind, count = bits.take(3), bits.take(24)
        end = len(out) + count
        if not count or end > size:
            raise ValueError("Bad block size")
        if kind == 3:
            # It starts at the next word
            start = bits.position - 2 * (bits.count // 16)
            recent = list(struct.unpack_from("<3I", data, start))
            start += 12
            out += data[start:start + count]
            bits.position = start + count + (count & 1)
            bits.count = bits.value = 0
            continue
        if kind not in (1, 2):
            raise ValueError("Unknown block type")
        aligned = make_table([bits.take(3) for _ in range(8)]) \
            if kind == 2 else None
        read_lengths(bits, main, 0, 256)
        read_lengths(bits, main, 256, len(main))
        read_lengths(bits, length_codes, 0, LENGTHS)
        main_table = make_table(main)
        length_table = make_table(length_codes)
        while len(out) < end:
            symbol = bits.symbol(main_table)
            if symbol < 256:
                out.append(symbol)
                continue
            symbol -= 256
            length = symbol & 7
            if length == 7:
                length += bits.symbol(length_table)
            length += SMALLEST_MATCH
            slot = symbol >> 3
            if slot < 3:
                offset = recent[slot]
                recent[slot], recent[0] = recent[0], offset
            else:
                extra = EXTRA[slot]
                if aligned and extra >= 3:
                    offset = bits.take(extra - 3) << 3
                    offset += bits.symbol(aligned)
                else:
                    offset = bits.take(extra)
                offset += START[slot] - 2
                recent = [offset, *recent[:2]]
            if not 0 < offset <= len(out):
                raise ValueError("Bad match")
            start = len(out) - offset
            piece = out[start:start + length]
            out += (piece * (length // len(piece) + 1))[:length]
        if len(out) != end:
            raise ValueError("A match crosses the end of a block")
    if translate:
        undo_calls(out, translate)
    return bytes(out)


def undo_calls(out, size):
    """Targets of x86 calls are stored as addresses, whatever the data is"""
    at, last = 0, len(out) - 10
    while 0 <= (at := out.find(0xe8, at)) < last:
        target, = struct.unpack_from("<i", out, at + 1)
        if -at <= target < size:
            target += -at if target >= 0 else size
            struct.pack_into("<i", out, at + 1, target)
        at += 5
