#!/usr/bin/env python3
"""List the FAT32 partitions of an eMMC dump and check that the dump is whole.

    emmc_ls.py firmware/EMMC             list every file
    emmc_ls.py firmware/EMMC -x P/PATH   extract one file to the current folder
"""
import argparse
import array
import os
import struct


class Fat32:
    def __init__(self, f, base, limit):
        self.f, self.base, self.limit = f, base, limit
        b = self.read(0, 512)
        if b[82:90] != b'FAT32   ':
            raise ValueError('not FAT32')
        reserved, fats = struct.unpack_from('<HB', b, 14)
        self.sectors, fat_size = struct.unpack_from('<II', b, 32)
        self.root, = struct.unpack_from('<I', b, 44)
        self.cluster_size = b[13] * 512
        self.data = (reserved + fats * fat_size) * 512
        self.fat = array.array('I', self.read(reserved * 512, fat_size * 512))

    def read(self, offset, size):
        self.f.seek(self.base + offset)
        return self.f.read(size)

    def offset(self, cluster):
        return self.data + (cluster - 2) * self.cluster_size

    def chain(self, cluster):
        seen = set()
        while 2 <= cluster < min(len(self.fat), 0x0ffffff8):
            if cluster in seen:
                raise ValueError('loop in cluster chain')
            seen.add(cluster)
            yield cluster
            cluster = self.fat[cluster] & 0x0fffffff

    def content(self, cluster, size=None):
        out = b''.join(self.read(self.offset(c), self.cluster_size)
                       for c in self.chain(cluster))
        return out if size is None else out[:size]

    def missing(self, cluster):
        """Number of clusters of a file that lie beyond the end of the dump"""
        return sum(self.base + self.offset(c) + self.cluster_size > self.limit
                   for c in self.chain(cluster))

    def walk(self, cluster=None, path=''):
        lfn = {}
        d = self.content(cluster or self.root)
        for i in range(0, len(d), 32):
            e = d[i:i + 32]
            if len(e) < 32 or e[0] == 0:
                return
            if e[0] == 0xe5:
                lfn = {}
                continue
            if e[11] == 0x0f:
                lfn[e[0] & 0x1f] = e[1:11] + e[14:26] + e[28:32]
                continue
            name = b''.join(lfn[k] for k in sorted(lfn)).decode('utf-16le',
                                                                'replace')
            name = name.split('\0')[0]
            lfn = {}
            if e[11] & 8:
                continue
            if not name:
                ext = e[8:11].decode('latin1').strip()
                name = e[:8].decode('latin1').strip() + ('.' + ext if ext
                                                         else '')
            if name in ('.', '..'):
                continue
            first = struct.unpack_from('<H', e, 20)[0] << 16 | \
                struct.unpack_from('<H', e, 26)[0]
            size, = struct.unpack_from('<I', e, 28)
            full = path + '/' + name
            yield full, bool(e[11] & 0x10), first, size
            if e[11] & 0x10 and first:
                yield from self.walk(first, full)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument('dump')
    ap.add_argument('-x', metavar='P/PATH', help='extract, e.g. 1/DIR/FILE')
    args = ap.parse_args()
    limit = os.path.getsize(args.dump)
    with open(args.dump, 'rb') as f:
        mbr = f.read(512)
        for n in range(4):
            kind, = struct.unpack_from('<B', mbr, 450 + 16 * n)
            lba, count = struct.unpack_from('<2I', mbr, 454 + 16 * n)
            if not kind:
                continue
            fs = Fat32(f, lba * 512, limit)
            if args.x:
                part, want = args.x.split('/', 1)
                if int(part) != n + 1:
                    continue
                for path, is_dir, first, size in fs.walk():
                    if path[1:].lower() == want.lower() and not is_dir:
                        with open(os.path.basename(path), 'wb') as out:
                            out.write(fs.content(first, size))
                        return
                raise SystemExit('not found')
            print(f'== partition {n + 1}: LBA {lba:#x}, {count >> 11} MB in '
                  f'the partition table, {fs.sectors >> 11} MB in FAT32')
            files = bad = total = 0
            for path, is_dir, first, size in fs.walk():
                lost = fs.missing(first) if first else 0
                files += not is_dir
                total += size
                bad += bool(lost)
                print(f'{"<dir>" if is_dir else size:>12} {n + 1}{path}'
                      + (f'  [{lost} clusters missing]' if lost else ''))
            print(f'{files} files, {total >> 20} MB, {bad} incomplete')


if __name__ == '__main__':
    main()
