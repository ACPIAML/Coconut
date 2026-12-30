# Coconut - Volvo IHU emulator

Coconut emulates the IHU (Infotainment Head Unit) of a Volvo SPA system (Sensus).

It is built on [QEMU](https://www.qemu.org) and runs on Windows 10 and 11,
and on Linux.

![Coconut interface](screenshots/coconut_ui.png)

## AI WARNING

Coconut was developed PRIMARILY by artificial intelligence and guided by me.\
I have tested its code quality and it does its job. I make no claims on whether it's better than anything else.

Ideally I plan to clean the UI up to remove that AI stink that is on it. Read code at your own risk of death.

## Where do I get my dumps????

CoconutDumper! It's built on a custom SDK (no ClaudeIHU) and you can download a build [here](https://github.com/ACPIAML/CoconutDumper)

Coconut will give you instructions on how to use it when launching the program for the first time.

## Notable Features

- Can run an IHU (wow)
- Supports USB devices with passthrough and Android Auto
- VCM simulation + clock setting
- Debugger with breakpoints, memory, applications, etc.
- Running custom programs and installing custom packages from stock

## Notable Issues/HACKS

- The dumps never change, Coconut will write out what the IHU does to other files.
- Sound doesn't work yet (except the clicky clicks that the IHU does)
- Coconut DOES NOT EMULATE THE GPU!!! It patches the apps in memory and dynamically recompiles the shaders.
- FG_PCM.bin is pulled from the eMMC, which is kinda silly, but hey, it works!
- Coconut injects a startup application into the NK at runtime if you choose to have it
- DIM emulation is in the works
- Snapshots don't work if you use the "Replace Partitions" option
- Microphone no work
- COCONUT HAS ONLY BEEN TESTED WITH IHU 3.2/3.1, NO GURANTEES ARE MADE FOR 3.0!! (Start github issue)
- FM radio doesn't work (duh)
- Multi-finger gestures dont work 

## Quick start

1. Install Coconut with `Coconut-…-setup.exe` from the
   [releases](https://github.com/ACPIAML/Coconut/releases), or
   [build it yourself](#building).
2. Open Coconut and choose **Get started**. It shows how to dump your car with
   [Coconut Dumper](https://github.com/ACPIAML/CoconutDumper), and then helps you add
   your IHU.
3. Press **F5** to switch the IHU on.

To describe another IHU model, see [IHU models](frontend/coconut/boards/README.md).

## Android Auto

To use this **beta** feature, turn on **Android Auto** in the options menu.

On Windows the phone needs some drivers the first time:

1. Install [UsbDk](https://github.com/daynix/UsbDk/releases).
2. Turn off USB debugging on the phone and plug it into the PC. Start the IHU, and
   choose your phone in **USB > Plug in a USB device**.
3. The IHU shows an error, because the phone is now a new device for Windows. Leave
   it connected. In [Zadig](https://zadig.akeo.ie) choose **Options > List All
   Devices**, then the device with `18D1 2D00`, and install WinUSB for it.
4. Unplug the phone from the PC
5. Power off the IHU and then start it
6. Plug in the phone
7. Profit.

## Building

**Windows:** install [Python](https://www.python.org/downloads/) 3.10 or newer and
[MSYS2](https://www.msys2.org).

In MSYS run:

```bash
git submodule update --init
pacman -S --needed $(cat packaging/msys2-packages.txt)
bash scripts/build-windows.sh
```

Then open `Coconut.cmd`. For the installer, also install
[Inno Setup](https://jrsoftware.org/isinfo.php) and run `python packaging/build.py`.

**Linux** (Ubuntu 24.04):

Just run this:

```bash
git submodule update --init
bash scripts/install-deps.sh
bash scripts/build.sh
python3 -m pip install -r frontend/requirements.txt
PYTHONPATH=frontend python3 -m coconut
```

## Licence

Coconut is free software under the [GNU General Public License](LICENSE), version 2
or later. Its changed QEMU is at
[CoconutQEMU](https://github.com/ACPIAML/CoconutQEMU), under QEMU's own licences.
