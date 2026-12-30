"""Builds the programs for Windows CE: python agent/build.py [folder of qemu/]

Only needed after a change to the sources here. Needs the ARM tools and the
libraries of Platform Builder 7 in C:/WINCE700 (or WINCE700 in the environment).
With the folder it also updates the code for Windows CE that is part of QEMU.
"""
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
CE = Path(os.environ.get("WINCE700", "C:/WINCE700"))
TOOLS = CE / "sdk/bin/i386/arm"
PUBLIC = CE / "public/common"
LIBRARIES = [PUBLIC / "exp/lib/ARMV7/retail" / name
             for name in ("coredll.lib", "corelib1.lib")]
FLAGS = ["-c", "-W3", "-O1", "-GS-", "-X", "-DUNICODE", "-D_UNICODE",
         "-DUNDER_CE=700", "-D_WIN32_WCE=0x700", "-DWINVER=0x700", "-DARM",
         "-D_ARM_", "-DARMV7", f"-I{PUBLIC / 'sdk/inc'}",
         f"-I{PUBLIC / 'oak/inc'}"]


def tool(name, *arguments, folder):
    env = {**os.environ, "PATH": os.pathsep.join(
        (str(TOOLS), str(TOOLS.parent), os.environ["PATH"]))}
    subprocess.run([str(TOOLS / name), "-nologo", *map(str, arguments)],
                   cwd=folder, env=env, check=True, stdin=subprocess.DEVNULL)


def machine_code(path):
    """The instructions in an object file, with its branches filled in"""
    d = path.read_bytes()
    count, = struct.unpack_from("<H", d, 2)
    symbols, = struct.unpack_from("<I", d, 8)
    for i in range(count):
        name, size, start, relocations, _, n = struct.unpack_from(
            "<8s8xIIIIH", d, 20 + 40 * i)
        if name.rstrip(b"\0") == b".text":
            break
    words = list(struct.unpack_from(f"<{size // 4}I", d, start))
    for i in range(n):
        at, symbol, kind = struct.unpack_from("<IIH", d, relocations + 10 * i)
        assert kind == 3, "only branches can be relocated"
        target, = struct.unpack_from("<I", d, symbols + 18 * symbol + 8)
        words[at // 4] = words[at // 4] & 0xff000000 | \
            (target - at - 8) // 4 & 0xffffff
    return words


def main():
    with tempfile.TemporaryDirectory() as folder:
        for name in ("trap", "boot", "swap"):
            tool("armasm.exe", "-arch", "7", HERE / f"{name}.s", f"{name}.obj",
                 folder=folder)
        for name, parts in (("coconut-agent", ("agent", "trap")),
                            ("qt-install", ("qt-install",)),
                            ("video-test", ("video-test",))):
            tool("cl.exe", *FLAGS, HERE / f"{parts[0]}.c", folder=folder)
            tool("link.exe", "-subsystem:windowsce,7.00", "-machine:thumb",
                 "-nodefaultlib", "-entry:entry", f"-out:{HERE / name}.exe",
                 *(f"{part}.obj" for part in parts), *LIBRARIES,
                 folder=folder)
        code = {name: machine_code(Path(folder) / f"{name}.obj")
                for name in ("boot", "swap")}
    if len(sys.argv) < 2:
        return
    for name, target in (("boot", "agent_boot"), ("swap", "gl_swap")):
        words = code[name]
        lines = [", ".join(f"0x{w:08x}" for w in words[i:i + 4])
                 for i in range(0, len(words), 4)]
        path = Path(sys.argv[1]) / "hw/arm" / f"volvo_ihu_{target}.h.inc"
        path.write_text(f"/* Made from agent/{name}.s of Coconut by build.py */\n" +
                        ",\n".join(lines) + "\n", newline="\n")


if __name__ == "__main__":
    main()
