"""Apps for QtArbiter, which runs the tiles of the IHU.

A package is a folder or a ZIP with a ManifestFile.ini next to the app's
files. A ZIP may have it in a folder, or hold several packages.
"""
import io
import ntpath
from pathlib import Path
import re
import zipfile

MANIFEST = "manifestfile.ini"
# What QtArbiter reads from [Common], and Coconut checks
FILES = ("ViewProcessName", "IconPath", "IconPathMinimized", "IconPathOTA")
LIMIT = 1 << 30


class PackageError(Exception):
    pass


def read_manifest(data):
    """The values in [Common]"""
    try:
        text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff")
                           else "utf-8-sig")
    except UnicodeDecodeError:
        raise PackageError("ManifestFile.ini is neither UTF-8 nor "
                           "UTF-16") from None
    values, section = {}, ""
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("["):
            section = line[1:].split("]")[0].strip().lower()
        elif section == "common" and "=" in line and line[0] not in ";#":
            key, value = line.split("=", 1)
            value = value.strip()
            value = value[1:].split('"')[0] if value.startswith('"') \
                else value.split(";")[0].strip()
            values.setdefault(key.strip().lower(), value)
    return values


class Package:
    def __init__(self, files):
        """files: {path with forward slashes: a function that reads it}"""
        self.files = {name: read for name, read in files.items()
                      # Left over from making update files for the car
                      if "/" in name or
                      not name.lower().endswith((".vbf", ".vbf.bak"))}
        self.names = {name.lower(): name for name in self.files}
        self.manifest = self.files[self.names[MANIFEST]]()
        values = read_manifest(self.manifest)
        self.id = values.get("packageid", "")
        if not re.fullmatch(r"0[xX][0-9a-fA-F]{8}", self.id) or \
                not int(self.id, 16):
            raise PackageError("ManifestFile.ini has no valid PackageID, such "
                               "as 0x000000F4")
        self.id = f"0x{int(self.id, 16):08X}"
        self.name = values.get("applicationname")
        if not self.name:
            raise PackageError("ManifestFile.ini has no ApplicationName")
        self.version = values.get("applicationversion", "")
        for key in FILES:
            wanted = values.get(key.lower(), "").replace("\\", "/")
            if not wanted or wanted.lower() in self.names:
                continue
            if wanted == "app_pane.png" and "app_icon.png" in self.names:
                self.files[wanted] = self.files[self.names["app_icon.png"]]
                continue
            raise PackageError(f"{wanted} is missing, which ManifestFile.ini "
                               f"names as {key}")
        self.program = values.get("viewprocessname", "")
        for name in self.files:
            if not name.isascii():
                raise PackageError("QtArbiter only takes file names without "
                                   f"special characters, unlike {name}")

    def archive(self):
        """The ZIP for QtArbiter, with the manifest at the top. It is not
        compressed, as in the packages that are known to work."""
        result = io.BytesIO()
        with zipfile.ZipFile(result, "w", zipfile.ZIP_STORED) as z:
            folders = set()
            for name in sorted(self.files):
                parts = name.split("/")[:-1]
                for i in range(len(parts)):
                    folder = "/".join(parts[:i + 1]) + "/"
                    if folder not in folders:
                        folders.add(folder)
                        z.writestr(zipfile.ZipInfo(folder), b"")
                z.writestr(zipfile.ZipInfo(name), self.files[name]())
        return result.getvalue()


def split(files):
    """The packages among files, by where the manifests are"""
    tops = [name[:-len(MANIFEST)] for name in files
            if ntpath.basename(name).lower() == MANIFEST]
    # One inside another belongs to it
    tops = [t for t in tops
            if not any(t != other and t.startswith(other) for other in tops)]
    if not tops:
        raise PackageError("There is no ManifestFile.ini in it")
    return [Package({name[len(top):]: read for name, read in files.items()
                     if name.startswith(top)}) for top in sorted(tops)]


def load(path):
    """The packages in a ZIP or a folder"""
    path = Path(path)
    if path.is_dir():
        found = [p for p in path.rglob("*") if p.is_file()]
        size = sum(p.stat().st_size for p in found)
        files = {p.relative_to(path).as_posix(): p.read_bytes for p in found}
    else:
        try:
            # Read at once, so that the file is not kept open
            with zipfile.ZipFile(io.BytesIO(path.read_bytes())) as z:
                entries = [i for i in z.infolist() if not i.is_dir()]
                size = sum(i.file_size for i in entries)
                if size <= LIMIT:
                    files = {i.filename.replace("\\", "/"):
                             (lambda data=z.read(i): data) for i in entries}
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError):
            raise PackageError("It is not a ZIP file that can be "
                               "read") from None
    if size > LIMIT:
        raise PackageError("It is larger than 1 GB")
    return split(files)


def is_package(path):
    path = Path(path)
    if path.is_dir():
        return any(p.name.lower() == MANIFEST for p in path.iterdir())
    return path.suffix.lower() == ".zip"
