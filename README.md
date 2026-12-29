# Coconut

Coconut runs the infotainment unit (IHU) of a Volvo on your PC. It emulates the
hardware, so the unit's own bootloader, Windows CE and applications start from
unmodified dumps, and you can use them with the mouse.

It is built on [QEMU](https://www.qemu.org) and runs on Windows 10 and 11,
and on Linux.

> **You need dumps of your own IHU.** Coconut contains no software of Volvo or
> Mitsubishi Electric, and is not connected with either of them.

## What works

| | |
|---|---|
| ✅ | Bootloader, Windows CE and the home screen, in about a minute and a half |
| ✅ | Graphics, drawn by the PC's graphics card |
| ✅ | Touch with one finger, and the click when you tap |
| ✅ | Sound, hard disk, USB sticks |
| ✅ | Running your own programs and app packages in the IHU |
| ✅ | A live view of its programs, memory, and messages with the car |
| ✅ | A debugger with breakpoints, steps, backtraces and names of functions |
| ✅ | Snapshots: save the running IHU, and go on from there in seconds |
| ✅ | Internet over the PC, shown as Wi-Fi. Off by default. No online app has been tried yet |
| ❌ | Navigation: needs the map partition of the hard disk, which has not been dumped yet |
| ❌ | Phone calls and microphone. Bluetooth finds no devices |
| ❌ | The FM radio is silent, and music from a USB stick does not start |
| ❌ | Gestures with several fingers |
| ❌ | The Messages icon, and Settings > Sound > System volumes |

So far it has been tested with one unit: a Volvo SPA+ IHU made by Mitsubishi
Electric (Renesas R-Car H2), with software SPAPlus 12.02.00.01 for China.

## Quick start

1. Install Coconut with `Coconut-…-setup.exe` from the
   [releases](https://github.com/ACPIAML/Coconut/releases), or
   [build it yourself](docs/usage.md#build-it-yourself).
2. Choose **Add an IHU**, and follow the steps to select your dumps.
3. Press **F5** to switch the IHU on.

[Setup and use](docs/usage.md) has the details, Linux and what to do if
something does not work.

## Documentation

| | |
|---|---|
| [Setup and use](docs/usage.md) | Building, adding an IHU, controls, starting without the window, problems |
| [Your own programs](docs/programs.md) | Run programs and install app packages in the IHU |
| [How it works](docs/architecture.md) | The parts of Coconut, and what is emulated or imitated |
| [Development](docs/development.md) | Source files, building the parts, tests |
| [IHU models](frontend/coconut/boards/README.md) | Describe another model |
| [Firmware notes](docs/firmware.md) | Flash layout, NK image, memory map |
| [Where the storage contents come from](docs/storage-sources.md) | What needs a dump, what Volvo's package has, what the IHU makes itself |
| [Dump specification](docs/dump-spec.md) | What a program that dumps an IHU has to do |

## Your dumps stay yours

- Coconut never changes a dump. It keeps what the IHU writes in files of its own,
  see [Saved changes](docs/usage.md#saved-changes).
- Dumps can hold personal data, such as contacts, Wi-Fi passwords and the
  car's identification number. Do not publish them. Git ignores the folder
  `firmware/` for this reason.

## Licence

Coconut is free software under the [GNU General Public License](LICENSE), version 2
or later. Its changed QEMU is at
[CoconutQEMU](https://github.com/ACPIAML/CoconutQEMU), under QEMU's own licences.
