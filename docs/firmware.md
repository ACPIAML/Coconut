# Firmware notes

Unit: Volvo SPA+ IHU by Mitsubishi Electric ("Melco"), Renesas R8A7790,
Windows Embedded Compact 7 (`c:\wince700\platform\volvo_spa_plus`).

Items marked (inferred) come from static analysis and are not yet confirmed by
running the code.

## QSPI flash (4 MB)

The first 64 KB is little-endian. From 0x10000 on, every 32-bit word is stored
big-endian, because the boot code reads it with 32-bit SPI transfers. The dump
is a correct raw image: use it as is. The boot code uses Macronix commands.

| Offset | Backup | Load address | Contents |
|---|---|---|---|
| 0x00000 | none | 0xE6300000 | IPL, first stage |
| 0x10000 | 0x80000 | 0xE6310000 | IPL2: pin, clock and DRAM setup |
| 0x20000 | 0x90000 | 0x90010000 | Main bootloader ("Bloader") |
| 0x7C000 | 0xEC000 | 0xE6300000 | Another small image, purpose unknown |

Each is a CE image with its entry point at offset 0x1000 and `ECEC` at 0x40.

## NK image

Compression is **LZ4** (raw blocks), not LZSS. The file is split into 4 MB
slots, each an independent block with a 12-byte header:

| Field | Meaning |
|---|---|
| u32 | Sum of all 32-bit words after it in the slot |
| u32 | Decompressed size |
| u32 | Block size including the header |

Unpack with `tools/nk_unpack.py`. All 17 blocks of SPAPlus12.02.00.01 pass both
the size and checksum checks. Result: 0x932AE24 bytes, 407 modules, 150 files.

### Files and modules

The header (`ROMHDR`) lists modules, which are programs and libraries split into
sections, and plain files. Each module has a fixed address, and its room ends
where the next one begins. Sections and files may be compressed in pages: the
unpacked size as u24, the end of each page as u24, then LZX with a 64 KB window.
`frontend/coconut/nk.py` reads and replaces them, `lzx.py` unpacks them.

### Startup snapshot

The main image starts at sector 10,944,512 of the eMMC, and a snapshot of the
started Windows is at sectors 11,206,656 to 11,218,944. The snapshot stores the
checksum of the image it was made from, and the bootloader rejects it with any
other image.

For a full start, Coconut sends `46 4F 52 43 45 02 06 77` ("FORCE", 0x0206,
checksum) to the debug serial port. The bootloader reads it once, about half a
second after it has set up the port, and then ignores the snapshot.

## Memory map (from the OEM address tables)

| Virtual | Physical | Size | Used by |
|---|---|---|---|
| 0x80000000 | 0x40B00000 | 197 MB | both, NK image |
| 0x8C500000 | 0x4D000000 | 55 MB | both, CE RAM |
| 0x90000000 | 0x90000000 | 40 MB | kernel |
| 0x97900000 | 0x58D00000 | 1 MB | kernel |
| 0x90000000 | 0x90000000 | 7 MB | bootloader |
| 0x90800000 | 0x90800000 | 6 MB | bootloader |
| 0x91200000 | 0x91200000 | 217 MB | bootloader |
| 0x8FF00000 | 0xBFF00000 | 1 MB | bootloader |

The emulator has 4 GB of RAM, and the software uses the addresses above
0x100000000 too: Windows CE keeps a RAM disk at 0x1C0000000. The bootloader has
its backup RAM at 0xBFF00000. The real size is not confirmed on the unit.

The bootloader runs with the MMU on, so addresses in its log are virtual.
Seen so far: 0xB7B00000 is physical 0x18000000 (FPGA), 0xB7C00000 is physical
0x04000000 (PLD).

## Peripherals seen in boot code

- IPL: QSPI (E6B10000), watchdog, GPIO5, SRAM at E6300000
- IPL2: QSPI, clocks (E6150000), pin control (E6060000), DRAM controller
  (E6790000), PRR (FF000044)
- Bloader: TMU0/TMU1, GIC, DMAC0, SCIFB0, SCIFA0, HSCIF0, I2C2, display (DU,
  LVDS), video input, MMCIF0/1 (eMMC), audio clocks, on-chip SRAM, external bus
  at 0x10000000 (inferred: FPGA/PLD)

### Serial ports

- **SCIFB0 (E6C20000), sent by DMAC0 (E6708300): debug log**, 460800 bps.
  Confirmed in the emulator.
- SCIFA1 (E6C50000): control link of the LVDS display.
- HSCIF0 (E62C0000): sub-CPU.
- HSCIF1 (E62C8000): Bluetooth controller (CSR8311).
- FPGA offset 0x400: a 16550, with a register every 2 bytes. `com16550.dll` uses
  it on a full start. Nothing is connected to it in the emulator.

## Debug board

A development board on the external bus at 0x04000000. The bootloader,
`SYS.DLL`, `JITDbgrDLL.dll` and `kitl.dll` look for it.

| Offset | Meaning |
|---|---|
| 0x000 | EPSON S1R72V17 USB controller. 0x14 is written and read back to find older boards |
| 0x202 | 7-segment display, 0 is lit |
| 0x210 | Switches, 0 is on |
| 0x220, 0x222 | Force button in bit 3, 1 is pressed. 7 is written to 0x222 before it is read |
| 0x232 | 0xA5 on new boards |

- Windows CE starts `JITDbgrEXE.exe` for a crashed program. Only with the board,
  it opens a prompt (`:DBG:`) on SCIFB0.
- The kernel sets up SCIFB0 with SCSCR = 0x8020, so its receiver is off, and
  nothing in the OS image turns it on. The emulator passes on what is typed
  regardless while the board is connected. On a real IHU, the prompt should
  appear but not react (not tested).
- `kitl.dll` offers KITL over the board's USB port (RNDIS, 192.168.1.3), and the
  bootloader downloads. Neither is emulated.

## Secondary cores

The boot address goes in E6160010 (address >> 8, bit 4 enables it). Cores are
powered up through E6154010 and released from reset through E6160040. The
bootloader needs core 1, and the kernel contains the same wake-up code.

## Signals of the car

The sub-CPU is on the car's buses, and passes signals on in its own messages. A
message has a command, a subcommand and data. Bit 7 of the subcommand is set in
answers and in what the sub-CPU sends by itself. The programs in the image expect
these. Numbers have their high byte first.

| Message | Data |
|---|---|
| `85 85`, or `85 84` as the answer to `85 04` | On, ignition, backlight, infotainment, usage mode, car mode, energy level, power level |
| `96 8f`, the answer to `96 0f` | The same, and two bytes that are not known |
| `53 83`, also the answer to `53 03` | Gear: 0 P, 1 D, 2 R, 3 N |
| `a9 85` | Speed in steps of 0.00391 m/s, 2 bytes |
| `ad 8f`; `53 8a` for the parking camera | Motion: 1 to 3 standing, 4 and 5 forward, 6 and 7 backward |
| `ad 93` | Locks: state, and what has locked them |
| `ad 96` | 1 at night |
| `ae 99`, `ae 9a` | 1 if there is little fuel left, and for the warning |
| `af 80`, `af 81` | Fuel used, raw and filtered: a counter of 8 bits. The unit is not known |
| `af 84` | Distance: a counter of 8 bits, probably in m |
| `53 86`, the answer to `53 06` | Doors: front, rear and tail. The bits are not known, and it is not sent yet |

The usage mode goes from 0 to 4. The climate controls turn on with 4. Volvo's
names for them seem to be abandoned, inactive, convenience, active and driving.
A signal does not need to be repeated: the sub-CPU reports with messages of its
own when one is missing.

To try other messages, set the property `message` of `/machine/car` in QEMU to
the bytes in hexadecimal, for example `a9850de0`.

## Tap sounds

Windows CE does not make the clicks itself. HMIManager sends the sub-CPU the
message `95 04` with the number of a sound, 1 to 10 for touches. The sub-CPU
passes it to a sound processor. The sounds are on the eMMC at sector 11,796,480,
outside of the partitions. Software updates have them as `FG_PCM.bin`:

| Offset | Contents |
|---|---|
| 0 | `FGHD` |
| 4 | u32 size of the header |
| 20 | u32 number of sounds (58) |
| 24 | For each sound: u32 offset from the end of the header, u32 size |

Sounds are 48 kHz, 16-bit stereo. Number N plays entry N - 1, counted from 0
(inferred: the program of the sound processor is not available).

## Network

The IHU is 198.18.34.1/16 on the car's Ethernet: the chip's Ethernet controller
and a LAN9303 switch, which is set up over I2C (channel 2, address 0x0a). The
VCM, 198.18.32.1, is the gateway and name server. The two exchange messages on
UDP port 50000, with numbers in big endian:

| Offset | Contents |
|---|---|
| 0 | u16 service, u16 operation. The service is 0xa0 + the operation's high byte |
| 4 | u32 length of what follows |
| 8 | u32 handle. An answer has that of the request |
| 12 | u8 version (2) |
| 13 | u8 type: 0 request, 1 set without answer, 2 set, 3 request for notifications, 4 response, 5 notification, 6 cyclic notification, 0xe0 error, 0x70 acknowledgement |
| 14 | u8 1 if the data is not encoded, u8 0 |
| 16 | Data in ASN.1 PER, unaligned |

Both sides acknowledge every message. Without an answer, a request is sent three
times. Once per second, both send operation 0xff01 to 198.18.255.255, with 1 (VCM)
or 3 (IHU) as the first byte of the data.

`Telematics.exe` has a table with the names of all operations. The emulated VCM
knows these, and only acknowledges others:

| Operation | Name | Data of the response |
|---|---|---|
| 0x030a | ConnectivityStatus | 1 bit: connected |
| 0x030f | CurrentInternetSource | 8 bits, 0 to 3 |
| 0x0400 | WLANMode | Extension bit, 2 bits: 1 uses a Wi-Fi network |
| 0x040d | WLANSTAStatus | Mode, connection, and the networks with signal and security |
| 0x0b01 | DownloadStatus | Extension bit, bit for a list, 2 bits of status |

What the values of CurrentInternetSource and DownloadStatus mean is unknown. The
VCM always answers 0. The recordings in
<https://github.com/sls13n/vcm-simulator> helped to work this out.

## What the emulator replaces

- **Graphics**: the PowerVR GPU is not emulated. The functions of the EGL and
  OpenGL ES libraries are hooked in RAM, and the PC's OpenGL ES does the work.
- **Sub-CPU, FPGA, sound processor, Bluetooth**: only their answers are
  imitated, partly by guesswork.
- **AppLoader.exe**: on a full start it signals an event for NEventWatcher.exe
  and closes it a second later. Programs load slower here, so that could be too
  early, and the screen stayed black. It waits ten seconds, changed in RAM only.
