# Coconut - Volvo IHU emulator

Coconut emulates the IHU (Infotainment Head Unit) of a Volvo SPA system (Sensus).

It is built on [QEMU](https://www.qemu.org) and runs on Windows 10 and 11,
and on Linux.

![Coconut interface](screenshots/coconut_ui.png)

## AI WARNING

Coconut was developed PRIMARILY by artificial intelligence and guided by me.\
I have tested its code quality and it does its job. I make no claims on whether it's better than anything else.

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
   build it yourself with `scripts/build-windows.sh`.
2. Open Coconut and choose **Get started**. It shows how to dump your car, and then
   helps you add your IHU.
3. Press **F5** to switch the IHU on.

To describe another IHU model, see [IHU models](frontend/coconut/boards/README.md).

## Your dumps stay yours

- Coconut never changes a dump. It keeps what the IHU writes in files of its own.
- Dumps can hold personal data, such as contacts, Wi-Fi passwords and the
  car's identification number. Do not publish them. Git ignores the folder
  `firmware/` for this reason.

## Licence

Coconut is free software under the [GNU General Public License](LICENSE), version 2
or later. Its changed QEMU is at
[CoconutQEMU](https://github.com/ACPIAML/CoconutQEMU), under QEMU's own licences.
