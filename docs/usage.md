# Setup and use

## What you need

- Windows 10 (version 2004) or 11, 64-bit, or Linux
- Room for the dumps (7 GB for the eMMC)
- Dumps of your IHU, see below

On Windows, install Coconut with `Coconut-…-setup.exe`. It needs no administrator
rights. `Coconut-…-portable.zip` runs without being installed.

## Build it yourself

### Windows

You need [Python](https://www.python.org/downloads/) 3.10 or newer and
[MSYS2](https://www.msys2.org). In the **UCRT64** shell of MSYS2, from the folder of
Coconut:

```bash
git submodule update --init
pacman -S --needed $(cat packaging/msys2-packages.txt)
bash scripts/build-windows.sh
```

The result is `build/qemu`. Then open `Coconut.cmd`. The first start installs Qt into
`build/qt-deps`.

To make the installer too, install [Inno Setup](https://jrsoftware.org/isinfo.php)
and run `python packaging/build.py`.

### Linux

```bash
git submodule update --init
bash scripts/install-deps.sh
bash scripts/build.sh
python3 -m pip install -r frontend/requirements.txt
PYTHONPATH=frontend python3 -m coconut
```

`install-deps.sh` is for Ubuntu 24.04 and asks for your password. The result of the
build is `~/.cache/coconut/build/qemu-system-arm`. This also works in WSL 2: Coconut
in Windows uses it if there is no `build/qemu`, or if you choose WSL in **Emulator
settings**.

| Variable | Meaning |
|---|---|
| `COCONUT_BUILD` | Another folder for the build. `run.sh` uses it too |
| `JOBS` | Files to compile at the same time |

## Dumps

| Storage | Needed? | Contents |
|---|---|---|
| QSPI flash, 4 MB | Yes | Bootloader |
| eMMC, 6.4 GB | For Windows CE | Windows CE, applications, settings |
| Hard disk | No | Maps, voice recognition data, personal data |

Coconut has no dump program. [dump-spec.md](dump-spec.md) describes what one has
to do. File names do not matter: dumps are recognised by their contents. They may
be split into pieces (`.000`, `.001`, ...).

The bootloader refuses an eMMC that does not match the records in the QSPI
flash. If yours are from different software versions, Coconut makes a matching
copy of the flash at each start. The dump itself is not changed.

If you only have copied folders of the hard disk, name them `HDD1` to `HDD9`, and
Coconut can make a disk from them. Navigation needs `HDD2` with `MAP_DATA`, and
the media player needs `HDD4` and `HDD9` to exist, but they may be empty.

Without any copy of the hard disk, choose **Create a blank hard disk** in the
setup, or run `tools/make_hdd.py --empty OUTPUT.qcow2`. The IHU starts with it and
creates its own folders and databases. Maps, voice recognition and the owner's
manual are missing. Apps that need files from the disk may not work.

## Add and start an IHU

Open Coconut and choose **Add an IHU**: it asks for each dump, can search a folder for them, and checks
everything at the end.

| Key | Action |
|---|---|
| Ctrl+N | Add an IHU |
| Ctrl+E | Edit it: dumps, read-only disks, graphics, sound, processor cores, internet |
| F2 | Rename it |
| F5 | Start |
| F6 | Pause |
| F7 | Snapshots, see [below](#snapshots) |
| Ctrl+S | Save a screenshot |
| Ctrl+R | Repeat the last program, see [programs.md](programs.md) |
| Ctrl+L | Show or hide the boot log, a tab of the side panel |
| Ctrl+K | Show or hide the car, another tab |
| Ctrl+M | Show or hide the debugger, another tab |
| Ctrl+D | Show or hide the debug board, another tab |

The mouse is the touch panel. The button below the screen is the home button;
hold it for a long press. With `scripts/run.sh`, it is the Home key.

The home screen appears after about a minute and a half. Some applications need
longer.

Coconut is light or dark like your system. **Appearance** at the bottom left
changes that. The screen of the IHU itself stays as it is.

Your IHUs are saved in `%LOCALAPPDATA%\Coconut`, or `~/.local/share/coconut` on
Linux. Set
`COCONUT_HOME` to use another folder.

## Saved changes

The IHU can write to its disks, and finds everything again at the next start:
settings, app packages, files. The dumps themselves stay as they are. Coconut
keeps the changes in separate files, one for each disk, in
`%LOCALAPPDATA%\Coconut\changes`, or `~/.local/share/coconut/changes` on Linux and
in WSL. What was saved in WSL is copied at the first start without it.

- **Switch off** lets the IHU shut down like in the car, which takes about 25
  seconds. Click again to cut the power instead. What the IHU has not written yet
  is then lost, and the home screen may not show new apps at the next start.
  Before the home screen is ready, and with read-only disks, the power is always
  cut.
- **Read-only disks** in the options of an IHU: it can still write while it runs,
  but forgets that when it is switched off. It starts with the changes saved
  before.
- **Full start** in the options: the IHU normally continues from a snapshot of
  Windows that the maker put on the eMMC. With this, Windows starts from the
  beginning. A dump with a changed system needs it.
- **Discard what it saved…** in the menu goes back to the dumps, and deletes the
  snapshots.
- With another dump for a disk, that disk starts without the changes. They come
  back with the old dump. A duplicated IHU starts from the dumps, too.

## Start with patched files

**⋯ > Start with patched files…**, while the IHU is off, tries out changes to the
Windows CE image without touching the dumps.

- **Add…** or drag files into the list. Each replaces the file of the same name
  in the image, or one that you choose. The box in front of a file leaves it out
  for one start.
- **Save original…** gets a file out of the image, for example to edit it.
- **Choose an NK file…** starts another image instead of the one on the eMMC. It
  can be compressed as on the eMMC, unpacked, or a `B000FF` file. Files can be
  replaced in it, too.
- **Do not save to the disks during this run** keeps what a patch does away from
  your saved changes.

The header and the start of the boot log say what is patched. The next normal
start uses the original image again. The list is remembered, and the files are
read again at each patched start.

This is always a full start, so it takes longer. `nk.exe`, `kernel.dll` and
`kitl.dll` cannot be replaced one by one, only with another NK file. New files
cannot be added to the image.

## USB stick

**USB > Plug in a disk image…** plugs a stick into the only USB port. The image
is a FAT32 disk in raw or qcow2 format.

- The IHU writes to the image itself. Unplug the stick before you open the image
  in another program.
- **Read-only** in the same menu protects it, like the switch on some sticks. It
  can only be changed while nothing is plugged in.
- Dumps of an IHU are always read-only.

## Car

The **Car** tab drives the car that the IHU believes to be in. Changes apply at
once while the IHU runs. It hears them until you change them again, also after
a restart. They are forgotten when Coconut closes, and are not part of a
snapshot.

- **Speed**: drag the needle, or use the mouse wheel or the arrow keys. In park,
  the car shifts to drive first.
- **Gear**: P, R, N or D. Shifting to park stops the car.
- **Night**, **Locked** and **Low fuel**: click the headlights, the lock or the
  fuel cap in the picture, or use the boxes.
- **Ignition**: the climate controls turn on with **Driving**. The names of the
  five steps are guesses.

The programs in the IHU receive these signals, but few of them show something on
the screen. A car only tells the IHU whether there is little fuel left, not how
much. The average consumption does not change yet, and there are no doors yet.

## Debugger

The **Debugger** tab shows the registers and the memory of the IHU four times a
second, while it runs or is paused. It only reads. Bytes that change are marked
for a moment.

- Enter a hexadecimal address, or double-click a register to go to the address
  in it. The mouse wheel, the arrow keys and Page Up and Page Down move on.
- **Virtual** addresses are those that programs use. Below 80000000, they belong
  to the program that the chosen core is running at that moment, so what is shown
  there can jump from one program to another. **Physical** addresses always mean
  the same place.
- Right-click a byte to follow the address stored there, to watch it, or to copy
  what is shown.
- **Watched** addresses are saved with the IHU. Right-click one to go to it or to
  remove it.
- Devices are not shown, because reading one can change what it does.

While the IHU runs, the registers are a rough picture: they were not all read at
exactly the same moment. Pause it for exact ones.

To set breakpoints or step, use GDB, Ghidra or IDA on the same PC: turn on **GDB
server** in the options of the IHU, start it, and connect the debugger to
`localhost`, port 1234. The IHU stands still while the debugger has stopped it.
**Wait at power-on** keeps it at the first instruction until the debugger lets it
go on.

## Debug board

The IHU's software supports a board that its maker used for development. Cars do
not have it. **Connected** in the **Debug board** tab adds it to the IHU, also
while that is running. It is off at first.

With it, the debugger opens in the tab when a program crashes. Only after that,
it takes commands:

- `DM 40B02000` shows memory. Addresses are physical: in the crash report, they
  are the ones in brackets.
- `LS` lists the log files that the IHU keeps.
- `PM 40B02000` shows one byte and asks for a new value.
- It also knows `MM`, `FM`, `DL`, `ML`, `SO`, `HL` and `QT`. They are not
  explored, and those with an M may change memory.

The whole IHU stands still while the debugger is open, and no way to go on is
known. Use **Restart** when you are done. The registers and the stack of the program are in the boot log, just before
the debugger starts.

The display shows how far the bootloader has come. If the **Force button** is
pressed when the IHU starts, the bootloader looks for a download instead of
starting Windows CE. The board's USB port is not emulated, so nothing can be
downloaded yet.

## Snapshots

A snapshot holds everything as it is at one moment: memory, disks and the
picture, with all that runs. Loading one takes a few seconds, so it also saves
the wait for the home screen.

Press **F7** for the list. While the IHU runs, you can save a snapshot, or go
back to an earlier one. While it is off, you can start from one.

- Going back also undoes what the IHU has written to its disks since then. Save
  another snapshot first to keep that.
- Each one takes about 600 MB or more in the folder with the
  [saved changes](#saved-changes). Deleting one does not make the files smaller,
  but the next ones use its space.
- It belongs to the setup it was made with: the same dumps, model and number of
  processor cores. After an update of Coconut, older ones may not load.
- They do not work with read-only disks, and not while a USB stick is plugged in.
- Another graphics card or graphics setting usually works. If not, Coconut says
  so.

## Start without the window

`scripts/run.sh` starts the emulator from WSL or Linux, with the boot log in the
terminal. It uses the file names in
[firmware/README.md](../firmware/README.md). Press Ctrl+A, then X to quit. What
the IHU writes is lost here, unless you set `CHANGES`.

```bash
bash scripts/run.sh
```

| Variable | Meaning |
|---|---|
| `QSPI`, `EMMC`, `HDD` | Dumps in other places |
| `USB` | Image of a USB stick. The IHU can write to it |
| `USB_READONLY` | `1` if it should not |
| `UI` | `sdl` for a window, or `none` |
| `GPU` | `host` for the graphics card, or `software` |
| `AUDIO` | A QEMU audio driver such as `pa`, or `none` |
| `INTERNET` | `1` to let the IHU use the internet. It may contact Volvo's servers |
| `CHANGES` | Folder that keeps what the IHU writes, needed for snapshots |
| `LOG` | File for a list of accesses to hardware that is not emulated |

Further arguments go to QEMU, such as `-smp 2`.

For a snapshot, press Ctrl+A, then C, and enter `savevm NAME`. `loadvm NAME` goes
back to it. Ctrl+A, then C returns to the boot log. To start from it:

```bash
CHANGES=~/ihu-changes bash scripts/run.sh -loadvm NAME
```

## Problems

| Problem | What to do |
|---|---|
| The screen stays black, or the picture is wrong | Set Graphics to software |
| It is very slow | Check that Graphics uses the graphics card. Close other programs, or use fewer processor cores |
| No clicks when tapping | Turn on Sound in the options. The clicks come from the eMMC dump, so an incomplete one may lack them |
| Only the bootloader runs | The eMMC dump is missing or incomplete. `python3 tools/emmc_ls.py FILE` lists its files and shows gaps |
| Navigation stays on "Loading..." (载入…) | The maps on `HDD2` are missing |
| The build stops because memory runs out | `JOBS=2 bash scripts/build.sh` |
