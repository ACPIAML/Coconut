"""Where QEMU runs: as a Windows program, or in WSL. On Linux, just there."""
import os
from pathlib import Path
import subprocess
import sys

from . import INSTALLED, ROOT, bridge

WINDOWS = sys.platform == "win32"
# Made by scripts/build-windows.sh: QEMU and the libraries it needs
FOLDER = ROOT / "qemu" if INSTALLED else ROOT / "build" / "qemu"


def native(settings):
    """Whether QEMU is a Windows program"""
    if not WINDOWS:
        return False
    choice = settings.get("engine")
    if choice:
        return choice == "windows"
    return INSTALLED or (FOLDER / "qemu-system-arm.exe").is_file()


def build_folder(settings):
    if native(settings):
        return str(FOLDER)
    return settings.get("build") or "~/.cache/coconut/build"


def wsl_command(settings, *command):
    """A command where QEMU runs if it is not a Windows program"""
    if not WINDOWS:
        return list(command)
    name = settings.get("wsl")
    return ["wsl.exe", *(["-d", name] if name else []), "--exec", *command]


def bring_changes(settings, name):
    """Copy what an IHU saved while QEMU ran in WSL, at its first start here.
    The files there stay. Raises OSError"""
    target = Path(bridge.changes_folder(name))
    if INSTALLED or not native(settings) or target.exists():
        return False
    where = ["-d", settings["wsl"]] if settings.get("wsl") else []
    copying = target.with_name(target.name + ".copying")
    copying.mkdir(parents=True, exist_ok=True)
    script = (f'cd ~/.local/share/coconut/changes/"$1" 2>/dev/null || exit 9; '
              'cp -p ./* "$(wslpath -u "$2")"/')
    try:
        done = subprocess.run(
            ["wsl.exe", *where, "--exec", "sh", "-c", script, "sh", name,
             copying.as_posix()], capture_output=True, timeout=300,
            creationflags=bridge.NO_WINDOW)
    except FileNotFoundError:
        done = None                     # No WSL
    except subprocess.TimeoutExpired as error:
        raise OSError("WSL does not answer") from error
    if done and not done.returncode:
        copying.rename(target)
        return True
    for file in copying.iterdir():
        file.unlink()
    copying.rmdir()
    # 9: nothing saved there. Without WSL there is nothing either
    if done and done.returncode == 1:
        raise OSError("The changes saved in WSL could not be copied: " +
                      done.stderr.decode("utf-8", "replace").strip()[-300:])
    return False


def helper(name, script):
    """The start of a command for one of our scripts that run by themselves"""
    if INSTALLED:
        return [sys.executable, f"--{name}"]
    # Not pythonw.exe, which has no output
    python = Path(sys.executable)
    if python.name.lower() == "pythonw.exe":
        python = python.with_name("python.exe")
    return [str(python), "-u", str(script)]


def environment():
    """For these scripts, so that they find qemu-img"""
    return {**os.environ,
            "PATH": os.pathsep.join((str(FOLDER), os.environ["PATH"]))}
