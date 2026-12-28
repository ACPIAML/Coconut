# Your own programs

The **Programs** button works while an IHU runs, and so does dropping files on
the window. Ctrl+R repeats the last one, with the files as they are now.

An app package stays installed when the IHU is switched off, unless its disks are
read-only. See [Saved changes](usage.md#saved-changes). A program is gone, as
`\Temp` is in memory. No file of the dumps is changed.

## A program

An `.exe` for Windows CE 7 on ARM, or a folder with one and its files. It is
copied to `\Temp\Coconut` and started. The boot log shows what it prints, its exit
code, and where it crashed.

Windows CE gives such a program a screen of 1 x 1 pixels, so it cannot show a
window. Use an app package for that.

## An app package

A ZIP file or folder with a `ManifestFile.ini`. The IHU's own QtArbiter installs
it, and it gets a tile on the app page.

- QtArbiter is there about 45 seconds after power on. Coconut waits for it.
- The home screen does not show the first app since power on, so Coconut
  installs that one twice.

## How it gets there

Coconut starts a small program in Windows CE, `agent/`. It talks to the PC with a
processor instruction that only exists in the emulator, so it needs no driver.
You can turn it off in the options of an IHU.
