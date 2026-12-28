# Firmware

Put your own IHU's dumps here. Everything in this folder except this file is
ignored by git. None of it comes with Coconut, and it must not be published: it
is the manufacturer's software, and holds the owner's data.

The Coconut window finds dumps by their contents, whatever their names are.
`scripts/run.sh` looks for these names:

| File | Contents |
|---|---|
| `qspi.bin` | QSPI flash, 4 MB: the bootloader |
| `EMMC` | eMMC: Windows CE and the applications |
| `HDD.qcow2` | Hard disk, optional, see `tools/make_hdd.py` |

[docs/dump-spec.md](../docs/dump-spec.md) describes how to make the dumps.
