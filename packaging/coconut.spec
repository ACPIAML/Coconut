# PyInstaller: python -m PyInstaller packaging/coconut.spec
from pathlib import Path

ROOT = Path(SPECPATH).parent
data = [
    (ROOT / "frontend/coconut/boards", "coconut/boards"),
    (ROOT / "build/qemu", "qemu"),
    (ROOT / "agent/coconut-agent.exe", "agent"),
    (ROOT / "agent/qt-install.exe", "agent"),
    (ROOT / "docs", "docs"),
    (ROOT / "LICENSE", "."),
]
analysis = Analysis(
    [str(ROOT / "packaging/start.py")],
    pathex=[str(ROOT / "frontend"), str(ROOT / "tools")],
    datas=[(str(source), target) for source, target in data],
    hiddenimports=["match_qspi", "make_hdd"],
    excludes=["tkinter", "PySide6.QtNetwork"],
)
# Drawing without a graphics driver, which widgets do not need
analysis.binaries = [b for b in analysis.binaries
                     if "opengl32sw" not in b[0].lower()]
analysis.datas = [d for d in analysis.datas if "translations" not in d[0]]
exe = EXE(PYZ(analysis.pure), analysis.scripts, exclude_binaries=True,
          name="Coconut", console=False, icon=str(ROOT / "build/coconut.ico"))
COLLECT(exe, analysis.binaries, analysis.datas, name="Coconut")
