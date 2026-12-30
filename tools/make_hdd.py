#!/usr/bin/env python3
"""Build a hard disk image from the files of the IHU's disk partitions.

usage: make_hdd.py SOURCE OUTPUT.qcow2 [--size GIB]
       make_hdd.py --empty [--map] OUTPUT.qcow2 [--size GIB]

SOURCE holds a directory for each partition, named as Windows CE mounts them:
HDD (or HDD1) is the first partition, HDD2 the second and so on up to HDD9.
Partitions without a directory are left empty; other directories are ignored.
SOURCE is only read. With --empty all partitions are empty: the IHU starts with
such a disk too, and creates the folders and databases that it needs. With
--map, HDD2 gets the map without roads of make_map.py: without a map, navigation
does not start.

Windows CE looks for nine partitions, and its media player only works if HDD4
and HDD9 can be mounted. The layout of the original disk is not known. This
makes nine FAT32 partitions of the same size, the last six inside an extended
partition.
"""
import argparse
import os
import struct
import sys
import tempfile
import time

SECTOR = 512
ALIGN = 2048                    # sectors
PARTITIONS = 9
PRIMARY = 3
CLUSTER_SECTORS = 8
CLUSTER = CLUSTER_SECTORS * SECTOR
RESERVED = 32
EOC = 0x0FFFFFFF
ATTR_VOLUME, ATTR_DIR, ATTR_FILE, ATTR_LFN = 0x08, 0x10, 0x20, 0x0F
SHORT_CHARS = set(b"ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789!#$%&'()-@^_`{}~")


def fat_time(seconds):
    t = time.localtime(seconds)
    if t.tm_year < 1980:
        return 0, 0x21
    return (t.tm_hour << 11 | t.tm_min << 5 | t.tm_sec // 2,
            (t.tm_year - 1980) << 9 | t.tm_mon << 5 | t.tm_mday)


def short_name(name, used):
    """Return the 11-byte short name and whether a long name is needed."""
    stem, dot, ext = name.rpartition(".")
    if not dot or not stem:
        stem, ext = name, ""
    raw = [part.encode("ascii", "replace") for part in (stem, ext)]
    if (0 < len(raw[0]) <= 8 and len(raw[1]) <= 3 and
            not (dot and not ext) and
            all(c in SHORT_CHARS for c in raw[0] + raw[1])):
        short = raw[0].ljust(8) + raw[1].ljust(3)
        if short not in used:
            used.add(short)
            return short, False
    clean = [bytes(c if c in SHORT_CHARS else 0x5F
                   for c in part.upper() if c not in b" .") for part in raw]
    for n in range(1, 1000000):
        tail = b"~%d" % n
        short = (clean[0][:8 - len(tail)] + tail).ljust(8)
        short += clean[1][:3].ljust(3)
        if short not in used:
            used.add(short)
            return short, True
    raise ValueError(f"no short name left for {name}")


def entry(short, attr, cluster, size, mtime):
    clock, date = fat_time(mtime)
    return struct.pack("<11sBBBHHHHHHHI", short, attr, 0, 0, clock, date, date,
                       cluster >> 16, clock, date, cluster & 0xFFFF, size)


def long_entries(name, short):
    checksum = 0
    for c in short:
        checksum = ((checksum >> 1 | checksum << 7) + c) & 0xFF
    units = name.encode("utf-16-le")
    if len(units) > 510:
        raise ValueError(f"name too long: {name}")
    if len(units) % 26:
        units += b"\0\0"
        units += b"\xff" * (-len(units) % 26)
    parts = [units[i:i + 26] for i in range(0, len(units), 26)]
    out = b""
    for n in range(len(parts), 0, -1):
        p = parts[n - 1]
        order = n | (0x40 if n == len(parts) else 0)
        out += (bytes([order]) + p[:10] + bytes([ATTR_LFN, 0, checksum]) +
                p[10:22] + b"\0\0" + p[22:26])
    return out


class Volume:
    """A FAT32 volume that is written once, front to back."""

    def __init__(self, image, start, sectors, label):
        self.image, self.start, self.sectors = image, start, sectors
        self.label = label.encode("ascii").upper().ljust(11)
        fat = 0
        while True:             # the FAT covers what it leaves for data
            self.clusters = ((sectors - RESERVED - 2 * fat) //
                             CLUSTER_SECTORS)
            need = -(-(self.clusters + 2) * 4 // SECTOR)
            if need <= fat:
                break
            fat = need
        self.fat_sectors = fat
        if not 65525 <= self.clusters < 0x0FFFFFF5:
            raise ValueError("partition size not possible with FAT32")
        self.fat = [0x0FFFFFF8, EOC]
        self.files = 0

    def write(self, sector, data):
        self.image.seek((self.start + sector) * SECTOR)
        self.image.write(data)

    def allocate(self, size):
        """Reserve a chain of consecutive clusters."""
        count = -(-size // CLUSTER)
        first = len(self.fat)
        if first + count > self.clusters + 2:
            raise ValueError("the files do not fit: use a larger --size")
        self.fat += range(first + 1, first + count)
        self.fat.append(EOC)
        return first

    def cluster_sector(self, cluster):
        return (RESERVED + 2 * self.fat_sectors +
                (cluster - 2) * CLUSTER_SECTORS)

    def add_file(self, path):
        with open(path, "rb") as f:
            data = f.read()
        self.files += 1
        if not data:
            return 0, 0
        first = self.allocate(len(data))
        self.write(self.cluster_sector(first), data)
        return first, len(data)

    def add_directory(self, path, parent=None):
        names = sorted(os.listdir(path)) if path else []
        used, plan = set(), []
        for name in names:
            short, is_long = short_name(name, used)
            plan.append((name, short, long_entries(name, short)
                         if is_long else b""))
        size = sum(len(lfn) + 32 for _, _, lfn in plan)
        size += 32 if parent is None else 64
        first = self.allocate(max(size, 1))

        now = os.stat(path).st_mtime if path else time.time()
        if parent is None:
            data = entry(self.label, ATTR_VOLUME, 0, 0, now)
        else:
            data = entry(b".".ljust(11), ATTR_DIR, first, 0, now)
            data += entry(b"..".ljust(11), ATTR_DIR, parent, 0, now)
        for name, short, lfn in plan:
            full = os.path.join(path, name)
            mtime = os.stat(full).st_mtime
            if os.path.isdir(full):
                # A parent of 0 stands for the root directory
                cluster = self.add_directory(full, 0 if parent is None
                                             else first)
                data += lfn + entry(short, ATTR_DIR, cluster, 0, mtime)
            else:
                cluster, length = self.add_file(full)
                data += lfn + entry(short, ATTR_FILE, cluster, length, mtime)
        self.write(self.cluster_sector(first), data)
        return first

    def finish(self, serial):
        boot = bytearray(SECTOR)
        struct.pack_into("<3s8sHBHBHHBHHHII", boot, 0, b"\xeb\x58\x90",
                         b"MSWIN4.1", SECTOR, CLUSTER_SECTORS, RESERVED, 2,
                         0, 0, 0xF8, 0, 63, 255, self.start, self.sectors)
        struct.pack_into("<IHHIHH", boot, 36, self.fat_sectors, 0, 0, 2, 1, 6)
        struct.pack_into("<BBBI11s8s", boot, 64, 0x80, 0, 0x29, serial,
                         self.label, b"FAT32   ")
        boot[510:] = b"\x55\xaa"
        info = bytearray(SECTOR)
        struct.pack_into("<I", info, 0, 0x41615252)
        struct.pack_into("<III", info, 484, 0x61417272,
                         self.clusters + 2 - len(self.fat), len(self.fat))
        info[510:] = b"\x55\xaa"
        third = bytearray(SECTOR)
        third[510:] = b"\x55\xaa"
        for copy in (0, 6):
            self.write(copy, bytes(boot + info + third))
        table = struct.pack(f"<{len(self.fat)}I", *self.fat)
        for n in range(2):
            self.write(RESERVED + n * self.fat_sectors, table)


def table_sector(*entries):
    sector = bytearray(SECTOR)
    for n, (kind, start, count) in enumerate(entries):
        # Cylinders are of no use at this size: the LBA fields count
        struct.pack_into("<B3sB3sII", sector, 446 + n * 16, 0,
                         b"\xfe\xff\xff", kind, b"\xfe\xff\xff", start, count)
    sector[510:] = b"\x55\xaa"
    return bytes(sector)


def find_source(root, n):
    if root is None:
        return None
    names = [f"HDD{n}"] if n > 1 else ["HDD", "HDD1"]
    for name in names:
        path = os.path.join(root, name)
        if os.path.isdir(path):
            return path
    return None


class Qcow2:
    """Writes a new qcow2 file. Only what is written takes up space"""
    CLUSTER = 1 << 16

    def __init__(self, file):
        self.file = file
        self.size = self.position = 0
        self.clusters = {}              # number in the disk: place in the file
        self.end = self.CLUSTER         # after the header

    def truncate(self, size):
        self.size = size

    def seek(self, position):
        self.position = position

    def write(self, data):
        data = memoryview(data)
        while data:
            number, inside = divmod(self.position, self.CLUSTER)
            part = data[:self.CLUSTER - inside]
            place = self.clusters.get(number)
            if place is None:
                place = self.clusters[number] = self.end
                self.end += self.CLUSTER
            self.file.seek(place + inside)
            self.file.write(part)
            self.position += len(part)
            data = data[len(part):]

    def add(self, data):
        """Append a table. Returns its place"""
        place = self.end
        self.file.seek(place)
        self.file.write(data)
        self.end += -(-len(data) // self.CLUSTER) * self.CLUSTER
        return place

    def finish(self):
        used, per_table = 1 << 63, self.CLUSTER // 8
        tables = {}
        for number, place in self.clusters.items():
            table = tables.setdefault(number // per_table, [0] * per_table)
            table[number % per_table] = place | used
        count = -(-self.size // (self.CLUSTER * per_table))
        first = [0] * count
        for number, table in tables.items():
            first[number] = self.add(struct.pack(f">{per_table}Q",
                                                 *table)) | used
        first_place = self.add(struct.pack(f">{count}Q", *first))
        # Every cluster is used once, also those of these counts
        per_block = self.CLUSTER // 2
        clusters, blocks = self.end // self.CLUSTER, 0
        while blocks * per_block < clusters + blocks + 1:
            blocks += 1
        total = clusters + blocks + 1
        if blocks > per_table:
            sys.exit("The disk is too large")
        places = [self.add(struct.pack(f">{per_block}H", *(
            int(n * per_block + k < total) for k in range(per_block))))
            for n in range(blocks)]
        counts = self.add(struct.pack(f">{blocks}Q", *places))
        self.file.truncate(self.end)
        self.file.seek(0)
        self.file.write(struct.pack(
            ">4sIQIIQIIQQIIQQQQII", b"QFI\xfb", 3, 0, 0, 16, self.size, 0,
            count, first_place, counts, 1, 0, 0, 0, 0, 0, 4, 104))


def build(root, image, size_gib):
    slot = size_gib * 1024 * 1024 * 1024 // SECTOR
    size = slot - ALIGN         # the first ALIGN sectors hold a table
    image.truncate((slot * PARTITIONS + ALIGN * 2) * SECTOR)

    starts = [ALIGN + n * slot for n in range(PARTITIONS)]
    extended = starts[PRIMARY]
    entries = [(0x0C, start, size) for start in starts[:PRIMARY]]
    entries.append((0x0F, extended, slot * (PARTITIONS - PRIMARY)))
    mbr = bytearray(table_sector(*entries))
    struct.pack_into("<I", mbr, 440, 0x434F434F)
    image.write(mbr)

    for n in range(PARTITIONS):
        start = starts[n]
        if n >= PRIMARY:
            links = [(0x0C, ALIGN, size)]
            if n + 1 < PARTITIONS:
                links.append((0x05, starts[n + 1] - extended, slot))
            image.seek(start * SECTOR)
            image.write(table_sector(*links))
            start += ALIGN
        source = find_source(root, n + 1)
        volume = Volume(image, start, size, f"HDD{n + 1}")
        volume.add_directory(source)
        volume.finish(0x434F0000 + n)
        print(f"partition {n + 1}: {volume.files} files"
              + ("" if source or not root
                 else " (no directory: left empty)"))


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("source", nargs="?")
    parser.add_argument("output")
    parser.add_argument("--empty", action="store_true",
                        help="make a disk without files")
    parser.add_argument("--map", action="store_true",
                        help="with --empty: add a map without roads")
    parser.add_argument("--size", type=int, default=4,
                        help="size of each partition in GiB (default 4)")
    args = parser.parse_intermixed_args()
    if args.empty == bool(args.source):
        parser.error("give either SOURCE or --empty")
    if args.map and args.source:
        parser.error("--map is only for --empty")
    if args.source and not any(find_source(args.source, n + 1)
                               for n in range(PARTITIONS)):
        sys.exit(f"{args.source}: no HDD directories")

    temporary = args.output + ".tmp"
    with (tempfile.TemporaryDirectory() as folder,
          open(temporary, "w+b") as file):
        source = args.source
        if args.map:
            import make_map
            source = folder
            for market in make_map.MARKETS:
                make_map.make(os.path.join(folder, "HDD2"), market)
        image = Qcow2(file)
        build(source, image, args.size)
        image.finish()
    os.replace(temporary, args.output)
    print(f"wrote {args.output}")


if __name__ == "__main__":
    main()
