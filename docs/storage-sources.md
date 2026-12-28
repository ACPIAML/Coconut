# Where the storage contents come from

Which parts of the IHU's eMMC, hard disk and flash need a dump, and which can be
had without one. It compares one VIDA "IHU reload" package (SPAPlus 12.02.00.01,
15 VBF files) with our dumps. Other packages may be divided differently.

## Result

An eMMC and a hard disk made **only from the package**, together with a dumped
QSPI flash, start in the emulator up to the normal home screen. The IHU then
fills in its own files.

| Storage | Source |
|---|---|
| QSPI flash | **Dump.** The package has no boot loader |
| eMMC, partition 1 (`\SD`) | Package, the rest is made by the IHU |
| eMMC, partition 2 (`\SD2`), the applications | Package |
| eMMC, partition 3 | Nothing needed. It is empty in our dumps |
| eMMC, partition 4 (`\SD3`), speech data | **Dump**, or a speech package (see below). Without it, only speech is missing as far as seen |
| eMMC, system images behind the partitions | Package |
| `HDD1` (`\HDD`), voice recognition | **Dump** |
| `HDD2`, maps | **Dump**, or a map update |
| `HDD3` to `HDD8` | Package. The IHU adds its databases |
| `HDD9`, owner's manual | Package |

A hard disk with nine **empty** partitions also works, without the package: the
IHU starts, mounts them and creates folders and databases on `HDD5` to `HDD7`.
Navigation then says that it is not available. Only the home screen, the list of
apps and the radio were tried. `tools/make_hdd.py --empty` makes such a disk.

## What was checked

- **`HDD3` to `HDD8`**: all 197 files we had are identical to those in the package.
- **Partition 2**: all 1,306 files of the package are identical in the `EMMC`
  dump. The dump has five more, which are temporary files or made by Windows.
- **Partition 1**: 120 of 122 package files are identical. One differs
  (`System\ActivateDiagFastBoot.cfg`), and the noise control data is not kept
  here but behind the partitions.
- **Created by the IHU**: started with only the package's files on partition 1, it
  made 1,165 files in four minutes. 1,164 of them exist in the dump too, 1,018
  with the same contents: `sms\Config`, `Navi\SDM`, `Backup1`, `Backup2`,
  `AddressBook`, and some of `PROFDATA`.
- **Not created in that run**: 427 files of the dump. Mostly driver profiles
  (`PROFDATA`), then `SPEECH\SDS`, `Navi\MDM`, `UNLOCK`, `PartNumber`, `GENERATION`,
  `OTAManager` and the certificate. They seem to come from use, from the updater
  or from the car. The home screen does not need them.
- **`HDD9`**: the updater writes the owner's manual to this partition, and the
  manual's program reads `contents\index.xhtml` from it. The partition mounts with
  the image from the package. The manual itself has not been opened: the menu did
  not offer it.

## System images on the eMMC

| First sector | Image | Compared with the package |
|---|---|---|
| 10,747,904 | Updater (Swdl NK) | Identical |
| 10,944,512 | Main NK | Same version, another build: 3,186 of 154 million unpacked bytes differ, in those looked at build times and IDs |
| 11,206,656 | Startup snapshot | Differs. It belongs to its NK |
| 11,730,944 | SH core | Identical |
| 11,796,480 | Sounds (`FG_PCM.bin`) | Identical |
| 11,927,552 | Noise control (`ANC_Parameter.bin`) | Differs |
| 11,960,320 | Startup animation 1 | 98 % the same |
| 11,968,512 | Startup animation 2 | Identical |
| 12,976,128 | FPGA | Identical |

The flash holds size and checksum of four of them. `tools/match_qspi.py` adapts
a copy of the flash to the images.

## What the updater could install

Its messages name modules that are not in this package. So Volvo may offer them
for download too, under other part numbers:

- `SpeechDB(Image)`, written to the eMMC: very probably partition 4
- `BOOT LOADER1`, `BOOT LOADER2`, `BOOT SELECTOR`: contents of the QSPI flash
- `CDDB`, `Speech DB`, `Sirius` and others, written to the hard disk

There is no module for the maps.

## VBF files

A text header, then blocks of address (u32, big-endian), length (u32), data and
CRC (u16). Format `0x10` is compressed with LZSS: a flag bit, then an 8-bit byte
(1), or a 10-bit window position and a 4-bit length minus 2 (0). The window has
1,024 bytes and is filled from position 1. Position 0 ends the data.

In files for the IHU (`ecu_address = 0x1201`), block 0 is another text header. It
lists names, lengths, CRC-32 checksums and target folders of the contents.

| VBF | Contents |
|---|---|
| 32442622 | Main NK, SH core, startup snapshot |
| 32343730 | Updater NK |
| 32343706 | Applications (partition 2, raw FAT32) |
| 32442626 | Files for `\SD` and `HDD3` to `HDD8`, sounds, animations, FPGA, firmware of the sub-CPU and radio |
| 32247666 | Owner's manual (disk image with one FAT32 partition) |
| 32343641 | Noise control, sub-CPU configuration |
| 32343742, 32477230, 31444080 | Signal tables, local and traffic configuration, ODP |
| 32320186, 32479938 | For the central electronic module, not the IHU |
| Three more | Certificate, password and configuration **of one car** |

The last three are personal: do not share them. The emulator does not need them.
