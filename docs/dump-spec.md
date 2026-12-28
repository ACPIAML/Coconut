# IHU dump specification

What to read out of the car's infotainment unit (IHU) for the Coconut emulator.
This file is written for whoever builds the dumper and assumes no other
knowledge of the project.

Facts are marked where it matters:

- **[seen]**: observed in the unit's own software, its dumps or its boot log
- **[emulated]**: observed with an emulated disk or chip, so the real unit may
  differ
- **[unknown]**: not known. Detect it at run time, do not assume it

## 1. The short version

The owner can already run code on the unit, under Windows CE. Build a
**read-only** CE program that copies the following to external storage.

| # | What | Why | Priority |
|---|---|---|---|
| 1 | Partition table and details of every disk | The real layout is unknown | Must |
| 2 | Hard disk partition `HDD2` | Map data. Missing: navigation stays on "Loading..." | Must |
| 3 | Hard disk partition `HDD1` (mounted as `\HDD`) | Missing: voice recognition data and more | Must |
| 4 | QSPI flash and eMMC, from the same session | Our two dumps come from different software versions. For an IHU without dumps, the QSPI flash is a must | Should |
| 5 | Hard disk partitions `HDD3` to `HDD9` | Volvo's software package has their contents, see [Where the storage contents come from](storage-sources.md) | Not needed, except to learn the real layout |
| 6 | Registry, system information, backup RAM | Settings and state of a working unit | Should |
| 7 | Log of the messages to and from the sub-CPU | Our answers are partly guesses | Later, separate tool |
| 8 | Chip register snapshot | Our FPGA answers are guesses | Later, separate tool |

Items 1 to 3 alone are already very useful. Do them first, and do not delay
them for the rest. Items 7 and 8 carry more risk and belong in separate programs.

## 2. The target

- Volvo SPA+ IHU made by Mitsubishi Electric **[seen]**
- Renesas R-Car H2 (R8A7790): ARMv7, 4 Cortex-A15 cores, little-endian
- Windows Embedded Compact 7 (CE 7.0) **[seen]**. Not desktop Windows: no
  `kernel32.dll`, `\\.\PhysicalDrive0`, drive letters or current directory
- The unit's own programs are PE files with machine type `0x01C2` (Thumb),
  subsystem 9 (Windows CE GUI), OS and subsystem version 7.0, and import
  `COREDLL.dll` **[seen]**
- Import only from `coredll.dll` if possible, and link the C runtime statically
  or avoid it
- Paths are absolute and start with a backslash, such as `\HDD2\MAP_DATA`
- Software version of our NK image: SPAPlus 12.02.00.01, China region. The
  version now in the car may differ **[unknown]**: record it

Take structures and IOCTL codes from the Windows Embedded Compact 7 headers
(`storemgr.h`, `diskio.h`, `fsioctl.h`, `pkfuncs.h`), not from memory or from
desktop Windows headers.

## 3. Rules

The unit is in a real car, and there may be no way to repair it.

1. **Never write to internal storage**: no `IOCTL_DISK_WRITE`, format, partition
   change, erase, delete, file repair or registry write. Open internal files and
   disks with read access only. This includes log files: they go to the external
   storage or to memory.
2. **Check the destination before writing.** It must be external storage, and
   not `\HDD*`, `\SD*`, `\ramdisk` or the root. See section 4. If unsure, stop.
3. Do not unmount, dismount or remount internal partitions. Programs use them.
4. Do not send ATA commands that change state. In particular none of the
   security commands: a wrong one can lock the disk for good.
5. Do not change eMMC settings (`SWITCH` command, `EXT_CSD`).
6. Do not send messages to the sub-CPU or the car's networks.
7. Be gentle: run at low thread priority, one disk read at a time, with a short
   pause between reads. The unit has to stay responsive. A watchdog may reset it
   if it does not (whether it does is **[unknown]**).
8. On a read error, retry at most 3 times, record the range, and go on. Do not
   keep hammering a failing disk.
9. Everything can be interrupted at any moment, as the unit may switch off by
   itself. A restart must continue where it stopped.

## 4. Destination

A USB drive is the obvious choice. The size needed is **[unknown]**, because we
do not know the size of the hard disk. Run the inventory (section 5) first and
let the owner choose the drive from the result.

- Detect the USB drive by listing the mounted volumes and stores with and
  without it. Its mount name is **[unknown]**.
- As a safeguard, require a marker file on it, such as `COCONUT_DUMP.txt`, and
  refuse to write to a volume without one.
- The unit has file system drivers for FAT, exFAT and NTFS (Tuxera) **[seen]**.
  Whether it accepts USB drives of every kind is **[unknown]**.
- Files on FAT32 are limited to 4 GiB minus 1 byte. Always **split into chunks**
  of 1 GiB: `name.img.000`, `name.img.001` and so on. The plain concatenation of
  the chunks must be the original.
- Check the free space before each chunk. When the drive is full, stop cleanly,
  so that the owner can go on with another drive.

## 5. Inventory (item 1)

Do this first, as a separate mode that takes seconds and writes a small text
file. It decides everything else.

**Stores and partitions.** With `FindFirstStore`/`FindNextStore`, `OpenStore`,
`FindFirstPartition`/`FindNextPartition`, list every field of `STOREINFO` and
`PARTINFO`: device name, store name, sector count, sector size, partition name,
type, size, file system, volume name, attributes. `FindNextStore` ends with error
259 (no more items), which is not a failure.

What to expect:

| Disk | Device name in our logs | Partitions |
|---|---|---|
| eMMC | `DSK0:` | 4 |
| Hard disk (SATA) | `DSK2:` **[emulated]** | 8, named `HDD1` to `HDD8`. Windows CE looks for a ninth, `HDD9` |
| Others | `DSK3:`, `DSK4:` **[emulated]** | Not identified |

**Do not hard-code the `DSK` numbers.** Identify the hard disk as the store whose
partitions are named `HDD1`, `HDD2` and so on, and the eMMC as the store with
13,434,880 sectors of 512 bytes.

The mount names differ from the partition names in one case: `HDD1` is mounted
as `\HDD`. The others are `\HDD2` to `\HDD9` **[seen]**.

**For every disk**, if the driver supports it:

- `IOCTL_DISK_GETINFO`, `IOCTL_DISK_GET_STORAGEID` (raw bytes as well as text)
- the ATA IDENTIFY DEVICE data (512 bytes), only if the driver already offers a
  call to read it. The software compares a "HW-Identifier" with the map data
  **[seen]**. We do not know which identifier it means, so record all of them

**For every mounted volume**: `GetDiskFreeSpaceEx`, `CeGetVolumeInfo`, and the
first 64 KiB of its partition.

**File list** of `\HDD` to `\HDD9`, `\SD`, `\SD2` and `\SD3`: full path, size,
attributes and all three times. It shows us what is there even if a copy fails.

## 6. Hard disk (items 2, 3 and 5)

### What we have and what is missing

| Partition | Mounted as | We have | Known contents |
|---|---|---|---|
| `HDD1` | `\HDD` | **Nothing** | `\HDD\SDS\ENGWRP`, `\HDD\SDS\ME_VR`, `\HDD\SDS\VRTBL`, `\HDD\_VERSION` (paths used by the software) |
| `HDD2` | `\HDD2` | **Nothing** | `\HDD2\MAP_DATA\CHN` with `DBINFO.ME`, `ROOT.NDS`, `ALLDATA.KWI` and more; perhaps `\HDD2\VRDB` |
| `HDD3` | `\HDD3` | 145 files, 90 MB | Qt files |
| `HDD4` | `\HDD4` | 3 files | `sms` |
| `HDD5` | `\HDD5` | 5 files | Personal data, see section 10 |
| `HDD6` | `\HDD6` | 41 files | Browser |
| `HDD7` | `\HDD7` | 2 files | Sirius radio |
| `HDD8` | `\HDD8` | 1 file | `Trash` |
| `HDD9` | `\HDD9` | Volvo's software package | Owner's manual. The media player refuses to work unless `HDD4` and `HDD9` are mounted |

For `HDD2`, copy **the whole partition**, not only the files named above. Those
are only the ones the software asked for before it gave up.

### Method A, preferred: raw image

Read the disk's sectors, either of the whole disk or one partition at a time:

- whole disk: `CreateFile` on the store's device name with `GENERIC_READ`, then
  `DeviceIoControl` with `IOCTL_DISK_READ` and an `SG_REQ`
- one partition: `OpenStore`, `OpenPartition`, then the same IOCTL. Sector
  numbers are then relative to the partition

Also save the first 1 MiB of the disk, and every partition table sector: with 8
partitions there will be an extended partition with a chain of tables, or a GPT.
We need the true start and length of each partition.

Read 64 KiB to 1 MiB at a time. Try once with a small read whether the driver
accepts the chosen size.

A raw image is best because it keeps the layout, the file system type and
anything outside the files. Two notes:

- **Large partitions that are mostly empty.** If space or time is short, read only
  the areas in use according to the FAT or exFAT allocation bitmap. Fill skipped
  areas with zeros, or leave them out and list them in the manifest. Save a full
  image if at all possible.
- **Live partitions.** `HDD5` and others are written while the unit runs, so their
  image can be slightly inconsistent. That is acceptable. `HDD1` and `HDD2` are
  probably hardly written to.

### Method B, fallback: copy files

If raw reading is refused, copy all files with `FindFirstFile`, `CreateFile` and
`ReadFile`:

- directories named exactly `HDD1` to `HDD9`, which is what our tool
  `tools/make_hdd.py` takes as input
- keep names, times, empty directories, and hidden and system files
- open with `FILE_SHARE_READ | FILE_SHARE_WRITE`, as other programs have files
  open. List files that cannot be opened and go on
- file sizes may exceed 4 GiB: use 64-bit sizes and the chunks of section 4

Method B for `HDD1` and `HDD2` is good enough to get navigation going. If time is
limited, do method B for `HDD2` first and raw images later.

### The disk's lock

The software contains the strings `HDD_ERR_SECURITY_UNLOCK` and
`HDD_SECURITY_LOCK_DIS` **[seen]**, so the disk may be protected with an ATA
password that the unit's driver supplies at startup. That is the main reason to
read it **inside the running unit**, where it is already unlocked. A disk taken
out and connected to a PC might not be readable. Do not try to remove or change
the lock.

## 7. QSPI flash and eMMC (item 4)

We have both, but they do not belong together: the checksums and sizes that the
flash records for the images do not match the eMMC. A new pair, read **in one
session without a software update in between**, would fix that.

**eMMC**: 6,878,658,560 bytes (13,434,880 sectors). Raw image, as in method A.
Partition table of our dump, to compare with:

| Partition | Type | First sector | Sectors |
|---|---|---|---|
| 0 | 0x0B | 34,816 | 1,800,192 |
| 1 | 0x0B | 1,835,008 | 1,310,720 |
| 2 | 0x0B | 3,145,728 | 1,310,720 |
| 3 | 0x0B | 4,456,448 | 6,291,456 |

The OS images are **behind the last partition**, from sector 10,944,512 (about
5.6 GB) on **[seen]**. The areas outside the partitions are needed too, so
read the whole device and not only the partitions.

**QSPI flash**: 4,194,304 bytes. The existing dump has the right format, so use
the method that made it if it is still available. Otherwise use the unit's own
flash driver and do not access the controller (physical `0xE6B10000`) directly
while CE runs, since the system uses it as well. The software guards it with a
mutex named `MUTEX_QSPI_FLASH_ACCESS` **[seen]**.

Byte order to expect: the first 64 KiB are little-endian. From `0x10000` on,
every 32-bit word is stored big-endian. Save the bytes as they are in the flash
and **do not swap anything**. To check: the raw dump has the ASCII text `ECEC` at
`0x40`, and `CECE` (the same word, big-endian) at `0x10040` and `0x20040`.

## 8. System state (item 6)

- **Registry**: every key and value of `HKEY_LOCAL_MACHINE`, `HKEY_CURRENT_USER`,
  `HKEY_CLASSES_ROOT` and `HKEY_USERS`, with type and raw data. Any text format is
  fine if it is lossless.
- **Processes and modules**: name, ID, load address and size (Toolhelp API).
- **Active drivers**: everything under `HKLM\Drivers\Active`.
- **Memory**: `GlobalMemoryStatus`. We assume 2 GiB of RAM at physical
  `0x40000000` to `0xBFFFFFFF`, which has not been confirmed.
- **Versions**: OS version, build number, and the contents of any `*VERSION*` or
  `*.VER` file in the file list.
- **Backup RAM**: 1 MiB at physical `0xBFF00000`. The bootloader keeps state in it.
  This is ordinary RAM and safe to read, but mapping physical memory
  (`MmMapIoSpace` or `VirtualCopy`) needs kernel mode. Skip it if the dumper only
  runs in user mode.
- **Boot log**, if there is a way to get it: the system sends it to a serial port
  (SCIFB0) at 460,800 baud.

## 9. Later: behaviour of the chips (items 7 and 8)

These are **not part of the first dumper**. They touch running hardware. Describe
the approach to the owner before building them.

### Sub-CPU messages

A second processor connects the unit to the car. Applications wait for its
messages before they start, and most of our answers are guesses. A log of real
traffic would let the emulator behave like a real car.

- Port HSCIF0, physical `0xE62C0000`, used by a CE serial driver
- One message: the sender sends `05`, the receiver answers `06`, then the sender
  sends `02`, length, payload, `03`, checksum, and the receiver answers `06` (or
  `15` if it was bad). The length counts everything after it. The checksum is the
  8-bit sum of the length, the payload and the `03`
- The payload starts with command, sub-command and address. Answers have bit 7
  set in the sub-command
- **Listen only.** Do not open the port or read the data register: that takes
  bytes away from the real driver. Copy the data where the driver or the
  communication program already has it, or use the unit's own logging if it has any
- Record time (ms), direction and raw bytes, from as early in the boot as possible
- Useful situations: a full start, ignition on and off, reverse gear, each steering
  wheel button, volume knob, FM tuning, climate buttons, doors, lights on and off.
  Note the time of each action. **Only with the car parked**

### Register snapshot

- FPGA: physical `0x18000000`, registers `0x000` to `0xFFF` (we also see accesses
  at `0x2000` to `0x200F`). PLD: physical `0x04000000`
- **Reading can have side effects.** Never read FPGA offset `0xD20`: it takes a
  received value away from the driver
- Read only registers known to be read by the unit's own software, with the same
  access size. The most used ones: 32-bit `0x000`, `0x004`, `0x700`, `0x710`,
  `0x720`, `0xD00`; 16-bit `0x002`, `0x004`, `0x010`, `0x500` to `0x50A`
- Never scan SoC register areas: reading a module without a clock can hang the unit

## 10. Privacy

The dumps contain personal data. The software has places for contacts, messages,
routes and destinations (`HDD4`, `HDD5`), and the registry and eMMC may hold phone
pairings, Wi-Fi passwords, the vehicle's VIN and serial numbers.

- The dumper must not use any network
- Do not upload dumps or put them in a public repository or bug report. The map
  data is also licensed to the map supplier
- `HDD1` and `HDD2` are the ones we need most and probably the least personal

## 11. Output

```
COCONUT_DUMP.txt            marker file, made by the owner
dump/
  inventory.txt             section 5
  files.csv                 file list
  dump.log                  everything the dumper did, with times
  manifest.csv              see below
  progress.dat              for continuing after an interruption
  hdd/
    start.bin               first 1 MiB of the disk
    tables.bin              partition table sectors, with their numbers in the manifest
    HDD1.img.000 ...        method A
    HDD2.img.000 ...
    HDD2/MAP_DATA/...       method B
  emmc/EMMC.img.000 ...
  qspi/qspi.bin
  system/registry.txt, processes.txt, drivers.txt, backup_ram.bin
```

One line in `manifest.csv` for each output file:
`path, source, first sector, sector count, bytes, sha256, status`, where the
status is `ok`, `partial` or `errors`. List unreadable ranges in extra lines, with
the source and sector range. They are filled with zeros in the image.

## 12. Checks

By the dumper:

- After each chunk, flush it, read it back from the USB drive and compare its
  SHA-256 with that of the data read from the source.
- Only then record the chunk as done in `progress.dat`.

On a PC, before the unit's data is relied on:

- The size of each image equals its sector count times the sector size.
- Each partition image starts with a valid boot sector, and can be opened with a
  tool such as 7-Zip.
- `HDD2` contains `MAP_DATA`, and in the region's directory `DBINFO.ME` or
  `ROOT.NDS`.
- `EMMC` has the size given in section 7.
- `qspi.bin` has `ECEC` at `0x40` and `CECE` at `0x10040`.

## 13. Suggested order of work

1. Inventory mode only. Run it, and look at the result together with the owner.
2. Copy one small partition (`HDD8`) to test speed, chunks, continuing after an
   interruption, and checks.
3. `HDD2`, then `HDD1`.
4. QSPI and eMMC in one session, then the system state, then the rest of the hard
   disk if there is time.

Before a long copy, work out the time from the speed measured in step 2. Reading
can take hours, so the car needs a **battery charger or another safe power
supply**. Do not run the engine in a closed space.

## 14. Questions the inventory should answer

- How large is the hard disk, and how large is each partition?
- Which file system is on each partition?
- Is the partition table MBR or GPT?
- Which `DSK` number does each disk have, and what are the unidentified ones?
- Under which name is a USB drive mounted?
- Which region directory is in `\HDD2\MAP_DATA`?
