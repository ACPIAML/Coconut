# Development

## Folders

| Path | Contents |
|---|---|
| `qemu/` | QEMU 11.2.0 with the IHU, as a submodule. See [architecture.md](architecture.md) |
| `frontend/` | The Coconut window, in Python and Qt |
| `agent/` | The helper program in Windows CE, and its build |
| `scripts/` | Build and start |
| `packaging/` | The Windows app and its installer |
| `tools/` | Tools for dumps |
| `firmware/` | Your dumps, ignored by git |

## The window

| File in `frontend/coconut/` | Contents |
|---|---|
| `boards/` | The IHU models, as data. See its [README](../frontend/coconut/boards/README.md) |
| `images.py` | Recognises dumps and puts disks together |
| `machines.py` | Saved machines, and what QEMU needs to start one |
| `nk.py`, `lzx.py` | Read the Windows CE image, and replace files in it |
| `patched.py` | The window for a start with patched files |
| `bridge.py` | Runs next to QEMU, with only Python's standard library |
| `engine.py` | Where QEMU runs: Windows, WSL or Linux |
| `session.py`, `rfb.py` | A running machine, and its screens |
| `snapshots.py` | The list of snapshots |
| `agent.py`, `package.py` | Programs and app packages in the running IHU |
| `wizard.py`, `guide.py`, `editor.py` | The setup of an IHU |
| `window.py`, `screen.py`, `style.py` | The window |
| `panel.py`, `log.py` | The side panel, and its page with the log, which is also the console of the debugger. `SidePanel` describes how to add a page |
| `car.py` | The page to drive the car, with its graphics |
| `subcpu.py`, `messages.py` | The page with the messages of the sub-CPU, and what is known about them |
| `ce.py` | Finds the programs and modules of Windows CE in memory |
| `debugger.py`, `memory.py` | The window of the debugger, and how memory and registers are read. This needs a QEMU with `--enable-hmp` |
| `execution.py`, `commands.py` | Breakpoints, steps and backtraces, and the commands of the console |
| `arm.py`, `symbols.py` | ARM instructions as text, following the stack, and the names of functions |

The tests need Qt, but no dumps. In PowerShell, after `Coconut.cmd` has installed
Qt:

```powershell
cd frontend
$env:PYTHONPATH = "..\build\qt-deps"
python -m unittest
```

## QEMU

After a change, run `scripts/build-windows.sh`, or `scripts/build.sh` on Linux. For C files, QEMU's style check should
print no errors:

```bash
cd qemu
perl scripts/checkpatch.pl --no-tree -f hw/arm/volvo_ihu.c
```

- To see accesses to hardware that is not emulated: `LOG=hw.log bash scripts/run.sh`
- To debug with GDB, add `-s`, and `-S` to wait at the first instruction. Install
  `gdb-multiarch` and connect to `localhost:1234`.
- `volvo_ihu_break.c` has the breakpoints of Coconut's debugger. Their text is the
  property `breakpoints` of `/machine/execution`, one on each line: number, `x`,
  `r`, `w` or `a` for the kind, address, size, and the physical address of a page
  table for only one program, or 0. `hits` says why it has stopped, and writing a
  core number to `step` lets that core do one instruction.
- A device that remembers something needs a `VMStateDescription`, or snapshots
  lose it. OpenGL calls that change more than those used so far may need an entry
  in `hw/arm/volvo_ihu_gl_state.c.inc`.
- Use git for this folder from WSL. Git for Windows shows some symbolic links as
  changed.
- Parts of these changes were written with AI. The QEMU project has strict rules
  for that, see `qemu/AGENTS.md`, so do not send them there as they are.

- On Windows, OpenGL ES comes from ANGLE, which uses Direct3D 11.

## Releases

`.github/workflows/build.yml` tests each push on GitHub, and builds the Windows app
and QEMU for Linux. To release a version:

1. Change `VERSION` in `frontend/coconut/__init__.py`, and commit it.
2. Push a tag with the same number:

   ```bash
   git tag v0.1.0
   git push origin v0.1.0
   ```

3. GitHub makes a draft release with the installer, the portable version, the source
   and checksums. Try the installer, then publish the draft.

QEMU's licence (GPL 2) asks for the source of exactly what is shipped, so the commit
of the submodule `qemu/` must be public.

## The helper program

`agent/` contains built programs, so you only need this after a change to their
sources. It needs Platform Builder 7 in `C:\WINCE700`, or in the folder that the
variable `WINCE700` names. In Windows:

```powershell
python agent/build.py qemu
```

Then run `scripts/build.sh`, because the start-up code is part of QEMU.

## Tools

| Tool | Use |
|---|---|
| `emmc_ls.py` | List or extract the files of an eMMC dump, and check it for gaps |
| `make_hdd.py` | Make a hard disk image from copied folders |
| `match_qspi.py` | Make a copy of a QSPI dump that matches an eMMC dump |
| `nk_unpack.py` | Unpack the Windows CE image |
