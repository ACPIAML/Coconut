"""Builds the Windows app and its installer: python packaging/build.py

First build QEMU with scripts/build-windows.sh. The results are in build/dist:
the installer, and a .zip that runs without being installed.
"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "build" / "dist"
NEEDED = {"PySide6": "PySide6-Essentials", "PyInstaller": "pyinstaller"}


def version():
    text = (ROOT / "frontend/coconut/__init__.py").read_text(encoding="utf-8")
    result = re.search(r'^VERSION = "(.+)"$', text, re.M)[1]
    tag = os.environ.get("GITHUB_REF_NAME", "")
    if os.environ.get("GITHUB_REF_TYPE") == "tag" and tag != f"v{result}":
        sys.exit(f"The tag is {tag}, but VERSION in "
                 f"frontend/coconut/__init__.py is {result}")
    return result


def run(*command, **options):
    print(">", *command, flush=True)
    subprocess.run([str(c) for c in command], check=True, cwd=ROOT, **options)


def python_environment():
    """Packages for this go to a folder of their own"""
    folder = ROOT / "build" / "packaging-deps"
    if not all((folder / name).is_dir() for name in NEEDED):
        run(sys.executable, "-m", "pip", "install", "--quiet", "--target",
            folder, "-r", "frontend/requirements.txt", "pyinstaller>=6.11,<7")
    return {**os.environ, "PYTHONPATH": str(folder)}


def installer_program():
    found = shutil.which("iscc")
    places = [Path(os.environ[name]) for name in
              ("ProgramFiles(x86)", "ProgramFiles") if name in os.environ]
    places.append(Path(os.environ["LOCALAPPDATA"]) / "Programs")
    for place in places:
        for program in sorted(place.glob("Inno Setup */ISCC.exe")):
            found = found or program
    return found


def main():
    number = version()
    if not (ROOT / "build/qemu/qemu-system-arm.exe").is_file():
        sys.exit("First build QEMU with scripts/build-windows.sh")
    environment = python_environment()
    run(sys.executable, "packaging/icon.py", "build/coconut.ico",
        env=environment)
    run(sys.executable, "-m", "PyInstaller", "--noconfirm", "--log-level",
        "WARN", "--distpath", DIST, "--workpath", ROOT / "build/pyinstaller-work",
        "packaging/coconut.spec", env=environment)
    archive = shutil.make_archive(str(DIST / f"Coconut-{number}-portable"),
                                  "zip", DIST, "Coconut")
    print(f"Made {archive}")
    program = installer_program()
    if not program:
        if os.environ.get("CI"):
            sys.exit("Inno Setup is missing")
        print("No installer was made: Inno Setup is not installed")
        return
    run(program, "/Qp", f"/DVersion={number}", "packaging/installer.iss")


if __name__ == "__main__":
    main()
