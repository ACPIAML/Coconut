"""Recognise dumps by what is in them, whatever their file names are.

Dumps are only ever read.
"""
from array import array
from dataclasses import dataclass, field
from pathlib import Path
import re
import struct
import sys

SECTOR = 512
QSPI_SIZE = 0x400000
EMMC_FIRST_SECTOR = 34816
# Disks from the first versions of tools/make_hdd.py: 4 GiB for each partition
EIGHT_PARTITIONS = 8 * 4 * 1024 ** 3 + 2 * 1024 ** 2


class ImageError(Exception):
    pass


@dataclass
class Extent:
    path: str           # Empty: zeros
    offset: int
    bytes: int


@dataclass
class Partition:
    number: int
    offset: int
    bytes: int


@dataclass
class Info:
    kind: str           # qspi, emmc, hdd, partition or kernel
    size: int
    format: str = "raw"
    detail: str = ""
    problem: str = ""
    partitions: list = field(default_factory=list)


def size_text(size):
    for unit in ("bytes", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.{0 if size >= 100 or unit == 'bytes' else 1}f} {unit}"
        size /= 1024


class Image:
    """A disk made of one or more files, readable like an open file"""

    def __init__(self, extents):
        self.extents = extents
        self.size = sum(e.bytes for e in extents)
        self.position = 0
        self.files = {}

    @classmethod
    def open(cls, path):
        path = Path(path)
        parts = [path]
        # A dump in pieces: name.img.000, name.img.001 and so on
        if path.suffix == ".000":
            while (more := path.with_suffix(f".{len(parts):03}")).is_file():
                parts.append(more)
        try:
            return cls([Extent(str(p), 0, p.stat().st_size) for p in parts])
        except OSError as error:
            raise ImageError(error.strerror or str(error)) from error

    def __enter__(self):
        return self

    def __exit__(self, *_):
        for f in self.files.values():
            f.close()
        self.files.clear()

    def seek(self, position):
        self.position = position
        return position

    def read(self, length):
        result = []
        start = 0
        for extent in self.extents:
            inside = self.position - start
            if length > 0 and 0 <= inside < extent.bytes:
                count = min(length, extent.bytes - inside)
                result.append(self.read_extent(extent, inside, count))
                self.position += count
                length -= count
            start += extent.bytes
        return b"".join(result)

    def read_extent(self, extent, position, count):
        if not extent.path:
            return bytes(count)
        if extent.path not in self.files:
            self.files[extent.path] = open(extent.path, "rb")
        f = self.files[extent.path]
        f.seek(extent.offset + position)
        data = f.read(count)
        if len(data) != count:
            raise ImageError(f"{extent.path} is shorter than expected")
        return data

    def part(self, offset, length):
        """The extents that make up a range of this image"""
        result = []
        start = 0
        for e in self.extents:
            first = max(offset, start)
            last = min(offset + length, start + e.bytes)
            if first < last:
                result.append(Extent(e.path, e.offset + first - start
                                     if e.path else 0, last - first))
            start += e.bytes
        return result

    def replace(self, partition, other):
        """Return this image with the contents of a partition from another"""
        if other.size > partition.bytes:
            raise ImageError(
                f"{size_text(other.size)} do not fit into partition "
                f"{partition.number} ({size_text(partition.bytes)})")
        end = partition.offset + partition.bytes
        rest = partition.bytes - other.size
        return Image(self.part(0, partition.offset) + other.extents +
                     ([Extent("", 0, rest)] if rest else []) +
                     self.part(end, self.size - end))


def partition_table(sector):
    """The primary partitions of a master boot record"""
    result = []
    if len(sector) < SECTOR or sector[510:] != b"\x55\xaa":
        return result
    for n in range(4):
        status, kind = sector[446 + 16 * n], sector[450 + 16 * n]
        first, count = struct.unpack_from("<2I", sector, 454 + 16 * n)
        if status & 0x7f:
            return []
        if kind and first and count:
            result.append(Partition(n + 1, first * SECTOR, count * SECTOR))
    return result


def root_directory(image, start):
    """Upper-case names in the first cluster of a FAT32 root directory, or
    None if there is no FAT32 at this place"""
    image.seek(start)
    boot = image.read(SECTOR)
    if boot[82:87] != b"FAT32":
        return None
    reserved, fats = struct.unpack_from("<HB", boot, 14)
    fat_size, = struct.unpack_from("<I", boot, 36)
    root, = struct.unpack_from("<I", boot, 44)
    cluster = boot[13] * SECTOR
    image.seek(start + (reserved + fats * fat_size) * SECTOR +
               (root - 2) * cluster)
    data = image.read(cluster)
    names = set()
    for i in range(0, len(data), 32):
        if not data[i]:
            break
        if data[i] != 0xe5 and not data[i + 11] & 8:
            names.add(data[i:i + 11].decode("latin1").strip())
    return names


def identify_qspi(image):
    info = Info("qspi", image.size)
    image.seek(0x40)
    start = image.read(4)
    image.seek(0x10040)
    # Only the first 64 KiB are little-endian in the flash
    words = start, image.read(4)
    if words == (b"ECEC", b"CECE"):
        info.detail = "Bootloader found"
    elif b"ECEC" in words or b"CECE" in words:
        info.problem = ("The byte order was changed after dumping. Use the "
                        "original dump")
    else:
        info.problem = "No bootloader found"
    return info


def identify_disk(image, partitions):
    is_emmc = partitions[0].offset == EMMC_FIRST_SECTOR * SECTOR
    info = Info("emmc" if is_emmc else "hdd", image.size,
                partitions=partitions,
                detail=f"{len(partitions)} partitions")
    end = max(p.offset + p.bytes for p in partitions)
    if image.size < end:
        info.problem = (f"Incomplete: {size_text(end - image.size)} are "
                        "missing at the end")
    elif is_emmc:
        copies = [p.number - 1 for p in partitions if p.number in (2, 3) and
                  "APL" in (root_directory(image, p.offset) or ())]
        if copies:
            info.detail += ", applications in copy " + \
                " and ".join(map(str, copies))
        else:
            info.problem = "Neither partition 2 nor 3 has the applications"
    return info


def identify_partition(image, names):
    info = Info("partition", image.size)
    if "APL" in names:
        info.detail = "IHU applications"
    elif "MAP_DATA" in names:
        info.detail = "Map data"
    elif "PARTNU~1" in names or "SYSTEM" in names:
        info.detail = "IHU settings and data"
    else:
        info.detail = "FAT32 partition"
    image.seek(32)
    whole = struct.unpack("<I", image.read(4))[0] * SECTOR
    if image.size < whole:
        info.problem = (f"Incomplete: {size_text(whole - image.size)} are "
                        "missing at the end")
    return info


def qcow2_end(image):
    """Where its last data starts, apart from compressed data"""
    image.seek(0)
    header = image.read(48)
    bits, = struct.unpack_from(">I", header, 20)
    count, = struct.unpack_from(">I", header, 36)
    first, = struct.unpack_from(">Q", header, 40)
    if not 9 <= bits <= 21:
        raise ImageError("Not a usable disk image")

    def table(offset, entries):
        image.seek(offset)
        values = array("Q", image.read(entries * 8))
        if sys.byteorder == "little":
            values.byteswap()
        # The other bits are flags
        return [v & 0x00fffffffffffe00 for v in values if not v >> 62 & 1]

    last = first
    for offset in table(first, count):
        if offset:
            last = max(last, offset, *table(offset, (1 << bits) // 8))
    return last


def identify(path):
    """Return an Info, or None if the file is nothing we know"""
    try:
        with Image.open(path) as image:
            start = image.read(SECTOR)
            if start[:4] == b"QFI\xfb":
                size, = struct.unpack_from(">Q", start, 24)
                info = Info("hdd", size, "qcow2", "Disk image")
                if size == EIGHT_PARTITIONS:
                    info.problem = ("Has 8 partitions, but the media player "
                                    "needs 9. Make the disk again")
                elif len(image.extents) > 1 or \
                        Path(path).suffix == ".000":
                    # Only one of several pieces may have been copied
                    if qcow2_end(image) >= image.size:
                        info.problem = "Incomplete: the last pieces are missing"
                return info
            if image.size == QSPI_SIZE:
                return identify_qspi(image)
            if len(start) < SECTOR:
                return None
            names = root_directory(image, 0)
            if names is not None:
                return identify_partition(image, names)
            partitions = partition_table(start)
            if partitions:
                return identify_disk(image, partitions)
            if start[0x40:0x44] == b"ECEC":
                return Info("kernel", image.size, detail="Windows CE kernel")
    except (OSError, struct.error) as error:
        raise ImageError(str(error)) from error
    return None


def is_dump(info):
    """Whether this can only be from an IHU, and not a USB stick"""
    return info is not None and (
        info.kind in ("qspi", "emmc", "kernel") or len(info.partitions) > 1 or
        info.kind == "partition" and info.detail != "FAT32 partition")


def natural(path):
    return [int(t) if t.isdigit() else t
            for t in re.split(r"(\d+)", str(path).lower())]


def search(folder, depth=3):
    """Yield (path, Info) of all dumps in a folder and those inside it"""
    pending = [(Path(folder), 0)]
    while pending:
        folder, level = pending.pop(0)
        try:
            entries = sorted(folder.iterdir(),
                             key=lambda p: (len(p.name), natural(p)))
        except OSError:
            continue
        for path in entries:
            try:
                if path.is_dir():
                    if level < depth:
                        pending.append((path, level + 1))
                # Nothing we look for is smaller than the flash. Later pieces
                # of a dump belong to the first one
                elif (path.stat().st_size >= QSPI_SIZE and
                      not re.fullmatch(r"\.\d{3}", path.suffix.replace(
                          ".000", ""))):
                    info = identify(path)
                    if info:
                        yield str(path), info
            except (OSError, ImageError):
                continue
