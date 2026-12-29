#!/usr/bin/env python3
"""Make a copy of a QSPI dump whose image records match an eMMC dump.

    match_qspi.py QSPI EMMC OUTPUT

The bootloader refuses eMMC images that do not match the size and checksum
stored in the QSPI flash, which happens when the two dumps come from different
software versions. A record starts with
    u32 load address, u32 size, u32 checksum, u32 0, u32 eMMC sector
where the checksum is the inverted 32-bit sum of all words of the image. The
word at 0xf0 is the inverted sum of the record's bytes before it.

The flash also says which of the two application partitions of the eMMC is in
use. If that one has no applications in the eMMC dump and the other one does, the
copy selects the other one. The inputs are not modified.
"""
import array
import os
import struct
import sys

SLOT = 0x400000
RECORD_SUM = 0xf0
RECORDS = {0xf0000: "OS", 0x170000: "SH", 0x210000: "sound",
           0x210100: "ANC"}

# The boot area record is in the primary or backup sector. It holds the
# software loader, OS and applications in use (1 or 2), four more words,
# and the inverted sum of the bytes before it. The sector ends with the
# sum of all words before it and its inverse.
AREA_SECTORS, AREA_SECTOR_SIZE = (0x1e0000, 0x1f0000), 0x10000
AREA, AREA_SIZE = 0x60, 0x1c
APPLICATIONS = 2


def swap(d):
    """The dump holds every 32-bit word of this area in big-endian order"""
    a = array.array("I", d)
    a.byteswap()
    return a.tobytes()


def checksum(d):
    d += bytes(-len(d) % 4)
    return ~sum(array.array("I", d)) & 0xffffffff


def record_sum(rec):
    return ~sum(rec[:RECORD_SUM]) & 0xffffffff


def os_size(read, recorded):
    """The OS image is made of LZ4 blocks in 4 MB slots, see nk_unpack.py"""
    last = (recorded - 1) // SLOT * SLOT
    size = struct.unpack("<3I", read(last, 12))[2]
    return last + (size + 3 & ~3)


def has_applications(emmc, index):
    """Whether the FAT32 partition has a directory APL"""
    emmc.seek(446 + index * 16 + 8)
    start = struct.unpack("<I", emmc.read(4))[0]
    emmc.seek(start * 512)
    boot = emmc.read(512)
    if not start or boot[82:87] != b"FAT32":
        return False
    reserved, fats = struct.unpack_from("<HB", boot, 14)
    fat_size = struct.unpack_from("<I", boot, 36)[0]
    root = struct.unpack_from("<I", boot, 44)[0]
    cluster = boot[13] * 512
    emmc.seek((start + reserved + fats * fat_size) * 512 +
              (root - 2) * cluster)
    entries = emmc.read(cluster)
    return any(entries[i:i + 11] == b"APL        " and entries[i + 11] & 0x10
               for i in range(0, cluster, 32))


def match_applications(qspi, emmc, log, application_partition="auto"):
    """Partitions 2 and 3 are the copies 1 and 2 of the applications"""
    if application_partition not in ("auto", "2", "3"):
        raise ValueError(f"unknown application partition: {application_partition}")
    for offset in AREA_SECTORS:
        end = offset + AREA_SECTOR_SIZE
        sector = bytearray(swap(qspi[offset:end]))
        area = struct.unpack_from("<8I", sector, AREA)
        if area[7] != ~sum(sector[AREA:AREA + AREA_SIZE]) & 0xffffffff:
            continue
        inverse = checksum(sector[:-8])
        if struct.unpack_from("<2I", sector, AREA_SECTOR_SIZE - 8) == (
                ~inverse & 0xffffffff, inverse):
            break
    else:
        if application_partition != "auto":
            raise ValueError("no valid boot area record for the application partition")
        log("no valid boot area record: the first applications are used")
        return
    used = area[APPLICATIONS]
    if used not in (1, 2):
        raise ValueError(f"applications {used} in use: not 1 or 2")
    selected = used
    if application_partition != "auto":
        selected = int(application_partition) - 1
    elif not has_applications(emmc, used) and has_applications(emmc, 3 - used):
        selected = 3 - used
    if selected == used:
        log(f"applications: partition {used + 1}  (unchanged)")
        return
    log(f"applications: partition {used + 1} -> {selected + 1}")
    struct.pack_into("<I", sector, AREA + APPLICATIONS * 4, selected)
    struct.pack_into("<I", sector, AREA + AREA_SIZE,
                     ~sum(sector[AREA:AREA + AREA_SIZE]) & 0xffffffff)
    inverse = checksum(sector[:-8])
    struct.pack_into("<2I", sector, AREA_SECTOR_SIZE - 8,
                     ~inverse & 0xffffffff, inverse)
    qspi[offset:end] = swap(sector)


def os_sector(qspi):
    """Where the OS image is on the eMMC"""
    return struct.unpack_from("<I", swap(qspi[0xf0000:0xf0014]), 16)[0]


def match(qspi, emmc, log=print, size_of_os=None, *, application_partition="auto"):
    """Change the bytearray qspi to match the open eMMC dump. The size of the OS
    is only needed if it has another number of slots than before."""
    for offset, name in RECORDS.items():
        rec = bytearray(swap(qspi[offset:offset + RECORD_SUM + 4]))
        _, size, csum, _, sector = struct.unpack_from("<5I", rec)
        if record_sum(rec) != struct.unpack_from("<I", rec, RECORD_SUM)[0]:
            raise ValueError(f"no valid {name} record at {offset:#x}")

        def read(pos, length):
            emmc.seek(sector * 512 + pos)
            return emmc.read(length)

        new_size = size
        if name == "OS":
            new_size = size_of_os or os_size(read, size)
        new_csum = checksum(read(0, new_size))
        same = (size, csum) == (new_size, new_csum)
        log(f"{name:6} sector {sector:#x}: size {size:#x} -> "
            f"{new_size:#x}, checksum {csum:#010x} -> {new_csum:#010x}"
            f"{'  (unchanged)' if same else ''}")
        struct.pack_into("<2I", rec, 4, new_size, new_csum)
        struct.pack_into("<I", rec, RECORD_SUM, record_sum(rec))
        qspi[offset:offset + len(rec)] = swap(rec)
    match_applications(qspi, emmc, log, application_partition)


def main():
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    qspi_path, emmc_path, out_path = sys.argv[1:]
    if os.path.exists(out_path) and any(
            os.path.samefile(out_path, p) for p in (qspi_path, emmc_path)):
        sys.exit("the output must be a new file")
    with open(qspi_path, "rb") as f:
        qspi = bytearray(f.read())
    with open(emmc_path, "rb") as emmc:
        try:
            match(qspi, emmc)
        except ValueError as error:
            sys.exit(str(error))
    with open(out_path, "wb") as f:
        f.write(qspi)


if __name__ == "__main__":
    main()
