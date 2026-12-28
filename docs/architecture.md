# How it works

```mermaid
flowchart LR
    subgraph PC
        W[Coconut window<br>frontend/]
        B[bridge.py] --> Q[QEMU<br>qemu/]
        Q --> G[OpenGL ES<br>graphics card]
    end
    subgraph Emulated IHU
        C[Windows CE] --> A[Helper program<br>agent/]
    end
    W <-- one pipe --> B
    Q --- C
```

The window starts `bridge.py`, which starts QEMU. On Windows both can also run in
WSL. Control commands (QMP),
the serial port and the screens (VNC) share one pipe. On Windows,
QEMU connects to the bridge through ports that only the PC itself can reach. QEMU ends when the window does.

## Start of the IHU

1. QEMU copies the first 16 KB of the QSPI flash into on-chip memory, as the
   boot ROM does, and starts there.
2. Two small loaders set up the hardware, then the main bootloader reads the
   Windows CE image from the eMMC and unpacks it.
3. Windows CE starts its drivers. When it turns the GPU on, Coconut connects the
   graphics libraries to the PC.
4. The home screen starts, and then the applications.

[firmware.md](firmware.md) has the addresses and formats.

## What is emulated

The QEMU machine is `volvo-ihu`: 2 to 4 Cortex-A15 cores and 4 GB of memory.

| Part | Source in `qemu/hw/` |
|---|---|
| The R-Car H2 chip | `arm/rcar_h2.c` |
| Serial ports, I2C, QSPI | `char/rcar_scif.c`, `i2c/rcar_i2c.c`, `ssi/rcar_qspi.c` |
| eMMC, SATA, USB | `sd/rcar_mmcif.c`, `ide/rcar_sata.c`, `usb/rcar_usb.c` |
| DMA, timers | `dma/rcar_dmac.c`, `timer/rcar_tmu.c` |
| Display output | `display/rcar_du.c` |
| Sound output | `audio/rcar_sound.c` |
| Ethernet, with its switch | `net/rcar_ether.c`, `net/lan9303.c` |
| Core start, power | `misc/rcar_cpuctl.c`, `misc/rcar_sysc.c` |

## What is imitated

These parts answer well enough for the software to go on, but do not do what the
real ones do. Their files are in `qemu/hw/arm/`.

| Part | How |
|---|---|
| PowerVR GPU | `volvo_ihu_gl.c`, see below |
| Sub-CPU | `volvo_ihu_devs.c` answers its messages, and says how the car is equipped. Partly guesses |
| The car | `volvo_ihu_car.c` makes up speed, gear and other signals, and sends them as the sub-CPU |
| FPGA | `volvo_ihu_devs.c` |
| Debug board | `volvo_ihu_debug.c`, only answers while it is connected. Its USB controller has registers but does nothing |
| Display and touch panel | `volvo_ihu_display.c` turns the mouse into touches, and the Home key into the home button |
| Sound processor | `volvo_ihu_dsp.c` plays the clicks from the eMMC |
| VCM (mobile data, Wi-Fi) | `volvo_ihu_vcm.c` answers the first questions of the IHU and is its way to the internet |
| Bluetooth | `volvo_ihu_bt.c` can be set up, but finds no device |
| 2D engine, MediaLB | `display/rcar_2dg.c` and `misc/rcar_mlb.c` in `qemu/hw/`. They draw and transfer nothing |
| Everything else | `qemu/hw/misc/rcar_regbank.c` returns what was last written |

## Graphics

Emulating the PowerVR GPU would be very slow. Instead, Coconut finds the EGL and
OpenGL ES libraries in the Windows CE image in memory. It replaces the start of
each function with an instruction that calls QEMU, and the PC's OpenGL ES does
the work. This changes memory only, so an unmodified image works.

Applications bring some shaders as programs for the PowerVR GPU. They are
variants of one known pair, so Coconut writes equivalent source from the names in
them.

## Snapshots

QEMU saves the memory and the state of all devices in the files that hold the
changes of the disks, so both always fit together. Every device of the IHU
describes its state for that.

The state of the graphics is in the PC's OpenGL ES, which cannot save it as a
whole. `volvo_ihu_gl_state.c.inc` reads textures, buffers, shaders and settings
from it, and makes them again with the same names. Not saved are depth buffers,
which every picture starts anew. A texture or shader that cannot be read
makes saving fail with a message, rather than giving a wrong picture later.

The window notes what it knows about the IHU in `snapshots.json` next to these
files, such as the programs that run.

## Changes to QEMU itself

Apart from the new files, a few parts of QEMU were changed. They make several
emulated cores faster (waiting for locks and events), read the eMMC in larger
pieces, and add commands that the flash and eMMC drivers need.
