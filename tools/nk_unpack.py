#!/usr/bin/env python3
"""Unpack a compressed IHU NK image.

The file is a sequence of 4 MB slots. Each slot holds one independent block:
    u32 checksum, u32 output size, u32 block size (including this header)
followed by a raw LZ4 block. The rest of the slot is leftover data. The checksum
is the 32-bit sum of every little-endian word after it, up to the end of the slot.
"""
import array
import struct
import sys

SLOT = 0x400000
HEADER = 12


def lz4_block(d, p, end):
    out = bytearray()
    while True:
        token = d[p]
        p += 1
        n = token >> 4
        if n == 15:
            while True:
                b = d[p]
                p += 1
                n += b
                if b != 255:
                    break
        if p + n > end:
            raise ValueError(f"literals overrun block at {p:#x}")
        out += d[p:p + n]
        p += n
        if p == end:
            return out
        off = d[p] | d[p + 1] << 8
        p += 2
        if not 0 < off <= len(out):
            raise ValueError(f"bad match offset {off:#x} at {p:#x}")
        m = (token & 15) + 4
        if token & 15 == 15:
            while True:
                b = d[p]
                p += 1
                m += b
                if b != 255:
                    break
        start = len(out) - off
        if off >= m:
            out += out[start:start + m]
        else:
            out += (out[start:] * (m // off + 1))[:m]


def unpack(d):
    image = bytearray()
    for base in range(0, len(d), SLOT):
        csum, out_size, size = struct.unpack_from("<3I", d, base)
        if not HEADER < size <= min(SLOT, len(d) - base):
            raise ValueError(f"slot {base:#x}: bad block size {size:#x}")
        slot = d[base + 4:base + SLOT]
        slot += bytes(-len(slot) % 4)
        if sum(array.array("I", slot)) & 0xffffffff != csum:
            raise ValueError(f"slot {base:#x}: checksum mismatch")
        out = lz4_block(d, base + HEADER, base + size)
        if len(out) != out_size:
            raise ValueError(f"slot {base:#x}: got {len(out):#x}, "
                             f"expected {out_size:#x}")
        print(f"slot {base:#09x}: {size:#x} -> {out_size:#x} "
              f"at {len(image):#x}, checksum ok")
        image += out
    return image


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: nk_unpack.py COMPRESSED OUTPUT")
    with open(sys.argv[1], "rb") as f:
        image = unpack(f.read())
    with open(sys.argv[2], "wb") as f:
        f.write(image)
    print(f"wrote {len(image):#x} bytes")
