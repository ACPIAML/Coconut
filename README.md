# Coconut

Emulator for a car IHU based on the Renesas R-Car H2 (R8A7790, 4x Cortex-A15 +
4x Cortex-A7) running a customized Windows CE. It is built on QEMU.

## Layout

| Path | Contents |
|---|---|
| `qemu/` | QEMU submodule, pinned to v11.2.0 |
| `scripts/` | Dependency and build scripts, run inside WSL |
| `firmware/` | Local firmware dumps, ignored by git |
| `docs/` | Hardware and reverse engineering notes |

## Build

In WSL (Ubuntu 24.04), from this folder:

    git submodule update --init
    bash scripts/install-deps.sh
    bash scripts/build.sh

The result is `~/.cache/coconut/build/qemu-system-arm`.

## Status

- [x] QEMU base selected and pinned
- [ ] R-Car H2 SoC and IHU board model
- [ ] Bootloader runs
- [ ] Windows CE kernel boots
- [ ] GUI. Planned as a separate program that runs QEMU and controls it over
      QMP, so QEMU itself stays close to upstream.
