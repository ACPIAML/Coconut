"""Tests that need neither dumps nor QEMU: python -m unittest discover frontend"""
import copy
import io
import json
import os
from pathlib import Path
import sqlite3
import struct
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from PySide6.QtWidgets import QApplication, QLabel, QWidget

from coconut import (agent, android_auto, arm, bridge, car, ce, commands,
                     debug, debugger, dim, disk, engine, execution, images,
                     log, lzx, machines, memory, messages, nk, package, panel,
                     patched, session, style, subcpu, symbols, usb, welcome,
                     window, wizard)
from coconut.rfb import Rfb
from coconut.screen import ScreenView


def boot_sector(sectors, name=b"APL        "):
    """A FAT32 partition with one directory, 8 sectors before its data"""
    disk = bytearray(sectors * 512)
    struct.pack_into("<BHB", disk, 13, 1, 4, 2)
    struct.pack_into("<I", disk, 32, sectors)
    struct.pack_into("<I", disk, 36, 2)
    struct.pack_into("<I", disk, 44, 2)
    disk[82:87] = b"FAT32"
    disk[510:512] = b"\x55\xaa"
    disk[8 * 512:8 * 512 + 12] = name + b"\x10"
    return bytes(disk)


def boot_area(bank):
    sector = bytearray(0x10000)
    struct.pack_into(">7I", sector, 0x60, 2, 1, bank, 0, 1, 0, 0)
    struct.pack_into(">I", sector, 0x7c, ~sum(sector[0x60:0x7c]) & 0xffffffff)
    total = sum(value for value, in struct.iter_unpack(">I", sector[:-8]))
    struct.pack_into(">2I", sector, 0xfff8, total & 0xffffffff,
                     ~total & 0xffffffff)
    return sector


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        patch = mock.patch.dict(os.environ, COCONUT_HOME=folder.name)
        patch.start()
        self.addCleanup(patch.stop)

    def write(self, name, data):
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return str(path)


class ImageTests(Folder):
    def disk(self):
        data = bytearray(os.urandom(200 * 512))
        data[446:512] = bytes(64) + b"\x55\xaa"
        struct.pack_into("<B3x2I", data, 450, 11, 40, 60)
        struct.pack_into("<B3x2I", data, 466, 11, 100, 50)
        return bytes(data)

    def test_pieces_and_replacement(self):
        data = self.disk()
        for i in range(3):
            self.write(f"d.img.00{i}", data[i * 40000:(i + 1) * 40000]
                       if i < 2 else data[80000:])
        part = boot_sector(50)
        with images.Image.open(self.folder / "d.img.000") as disk, \
                images.Image.open(self.write("p", part)) as other:
            self.assertEqual(disk.read(disk.size), data)
            table = images.partition_table(data[:512])
            with disk.replace(table[0], other) as result:
                want = data[:40 * 512] + part + bytes(5120) + data[51200:]
                self.assertEqual(result.read(result.size), want)
                result.seek(39 * 512 + 7)
                self.assertEqual(result.read(1000), want[19975:20975])
            with self.assertRaises(images.ImageError):
                disk.replace(table[1], images.Image.open(
                    self.write("big", bytes(51 * 512))))

    def test_identify(self):
        flash = bytearray(images.QSPI_SIZE)
        flash[0x40:0x44], flash[0x10040:0x10044] = b"ECEC", b"CECE"
        info = images.identify(self.write("x", flash))
        self.assertEqual((info.kind, info.problem), ("qspi", ""))
        flash[0x10040:0x10044] = b"ECEC"
        self.assertIn("byte order",
                      images.identify(self.write("x", flash)).problem)
        info = images.identify(self.write("p", boot_sector(50)))
        self.assertEqual((info.kind, info.detail),
                         ("partition", "IHU applications"))
        cut = images.identify(self.write("p", boot_sector(50)[:20000]))
        self.assertIn("Incomplete", cut.problem)
        self.assertEqual(images.identify(self.write("d", self.disk())).kind,
                         "hdd")
        self.assertIsNone(images.identify(self.write("e", b"")))
        self.assertIsNone(images.identify(self.write("t", b"text" * 500)))


class MachineTests(Folder):
    def board(self, file, **values):
        self.write(f"boards/{file}.json", json.dumps(values).encode())

    def test_boards(self):
        self.board("mine", based_on="volvo-spa-ihu", name="Mine",
                   storage=[{"id": "hdd", "removed": True},
                            {"id": "emmc", "size": 5}])
        self.board("loop", based_on="loop", name="Loop")
        self.write("boards/bad.json", b"{")
        boards, problems = machines.load_boards()
        self.assertEqual(set(boards), {"volvo-spa-ihu", "mine"})
        self.assertEqual(len(problems), 2)
        slots = {s["id"]: s for s in boards["mine"]["storage"]}
        self.assertEqual(set(slots), {"qspi", "emmc"})
        self.assertEqual((slots["emmc"]["size"], slots["emmc"]["kind"]),
                         (5, "emmc"))
        self.assertEqual(boards["mine"]["machine"], "volvo-ihu")

    def test_options_and_library(self):
        self.board("b", name="B", machine="m", options=[{
            "id": "o", "name": "O", "default": "1", "choices": [
                {"id": "1", "name": "1"},
                {"id": "2", "name": "2", "args": ["-smp", "2"]}]}])
        library = machines.Library()
        for _ in range(2):
            library.save(machines.Machine(library.new_id("Å car"), "Å car",
                                          "b", options={"o": "2"},
                                          arguments="-x 'a b'"))
        again = machines.Library()
        self.assertEqual(len(again.machines), 2)
        request = machines.prepare(again, again.machines[0])
        self.assertEqual(request["args"], ["-smp", "2", "-x", "a b"])
        # For files that the board looks for itself
        again.remove(again.machines[0])
        self.assertEqual(len(machines.Library().machines), 1)

    def test_camera(self):
        library = machines.Library()
        flash = Path(self.folder, "flash.bin")
        with open(flash, "wb") as file:
            file.truncate(4 << 20)
        machine = machines.Machine("a", "Car", "volvo-spa-ihu", {
            "qspi": {"path": str(flash)}})
        camera = "volvo-ihu-camera.kind=5"
        self.assertIn(camera, machines.prepare(library, machine)["args"])
        machine.options["camera"] = "off"
        self.assertNotIn(camera, machines.prepare(library, machine)["args"])

    def test_names_and_debugger(self):
        library = machines.Library()
        self.assertEqual(library.new_name("Car"), "Car")
        self.board("b", name="B", machine="m")
        library = machines.Library()
        machine = machines.Machine("a", "Car", "b", debug_wait=True)
        library.save(machine)
        self.assertEqual(library.new_name("car"), "car 2")
        self.assertEqual(machines.prepare(library, machine)["args"], [])
        machine.debug_port = 1234
        self.assertEqual(machines.prepare(library, machine)["args"],
                         ["-gdb", "tcp:127.0.0.1:1234", "-S"])

    def test_application_pairing_uses_backup(self):
        flash = bytearray(b"\xff" * 0x200000)
        flash[0x1f0000:] = boot_area(2)
        disk = bytearray(32 * 512)
        struct.pack_into("<II", disk, 470, 1, 15)
        struct.pack_into("<II", disk, 486, 16, 15)
        disk[512:16 * 512] = boot_sector(15)
        disk[16 * 512:31 * 512] = boot_sector(15, b"EMPTY      ")
        with io.BytesIO(disk) as emmc:
            machines.match_qspi.match_applications(flash, emmc, lambda _: None)
            self.assertEqual(flash[0x1e0000:0x1f0000], b"\xff" * 0x10000)
            self.assertEqual(flash[0x1f0000:], boot_area(1))
            flash[0x1e0000:0x1f0000] = boot_area(2)
            machines.match_qspi.match_applications(
                flash, emmc, lambda _: None, "3")
            self.assertEqual(flash[0x1e0000:0x1f0000], boot_area(2))
            self.assertEqual(flash[0x1f0000:], boot_area(1))

    def test_gdb_in_the_setup(self):
        app = QApplication.instance() or QApplication([])
        machine = machines.Machine("a", "Car", "volvo-spa-ihu")
        dialog = wizard.IhuWizard(machines.Library(), machine)
        self.addCleanup(dialog.deleteLater)
        page = next(p for p in dialog.pages
                    if isinstance(p, wizard.OptionsPage))
        page.store(machine)
        self.assertEqual(machine.debug_port, 0)
        self.assertFalse(page.port.isEnabled() or page.wait.isEnabled())
        page.gdb.click()
        page.store(machine)
        self.assertEqual(machine.debug_port, 1234)
        page.port.selectAll()
        QTest.keyClicks(page.port, "2345")
        page.wait.click()
        page.store(machine)
        self.assertEqual((machine.debug_port, machine.debug_wait),
                         (2345, True))
        self.assertTrue(app)

    def test_texts_in_the_setup_are_whole(self):
        """Some of these lengths need a new line in any font"""
        app = QApplication.instance() or QApplication([])
        page = wizard.Page(None, "Page", "Page")
        self.addCleanup(page.deleteLater)
        card = wizard.Card()
        labels = [wizard.words("word " * n) for n in range(5, 60)]
        for label in labels:
            card.column.addWidget(label)
        page.column.addWidget(card)
        page.finish()
        page.show()
        for width in (560, 730, 1000):
            page.resize(width, 600)
            app.processEvents()
            for label in labels:
                self.assertGreaterEqual(
                    label.height(), label.heightForWidth(label.width()),
                    (width, len(label.text())))

    def test_disk_folders(self):
        for name in ("HDD10", "hdd3", "HDD1", "Other"):
            (self.folder / "d" / name).mkdir(parents=True)
        self.assertEqual(machines.disk_folders(self.folder / "d"),
                         ["HDD1", "HDD3"])

    def test_disk_builder(self):
        """The blank disk gets no source, and the other one does"""
        self.app = QApplication.instance() or QApplication([])
        fake = SimpleNamespace(library=SimpleNamespace(settings={
            "engine": "wsl"}))
        for source, empty in ((None, True), (self.folder, False)):
            maker = disk.DiskMaker(fake.library)
            with mock.patch.object(disk, "QProcess") as process:
                maker.start(source, self.folder / "new.qcow2")
            arguments = process.return_value.start.call_args[0][1]
            script = next(a for a in arguments if "exec python3" in a)
            self.assertEqual("--empty" in script, empty)
            self.assertTrue(maker.busy)

    def blank_window(self, choice="windows"):
        self.app = QApplication.instance() or QApplication([])
        board = machines.load_boards()[0]["volvo-spa-ihu"]
        slot = next(s for s in board["storage"] if s["id"] == "hdd")
        library = SimpleNamespace(settings={"engine": choice})
        window = disk.BlankDiskWindow(library, slot["blank_disk"])
        self.addCleanup(window.done, 0)
        return window

    def test_blank_disk_never_replaces_a_file(self):
        window = self.blank_window()
        dump = self.write("dump.qcow2", b"dump")
        for path in (dump, self.folder / "no" / "new.qcow2", "new.qcow2", ""):
            window.path.setText(str(path))
            self.assertFalse(window.create.isEnabled(), path)
            window.make()
            self.assertFalse(window.maker.busy)
        window.path.setText(str(self.folder / "new.qcow2"))
        self.assertTrue(window.create.isEnabled())

    def test_blank_disk_failure(self):
        window = self.blank_window()
        window.path.setText(str(self.folder / "new.qcow2"))
        with mock.patch.object(window.maker, "start"):
            window.make()
        self.assertFalse(window.create.isEnabled())
        window.maker.failed.emit("No space")
        self.assertEqual(window.problem.text(), "No space")
        self.assertTrue(window.create.isEnabled())

    @unittest.skipUnless(engine.WINDOWS, "Windows only")
    def test_disk_builder_windows(self):
        self.app = QApplication.instance() or QApplication([])
        window = self.blank_window()
        window.path.setText(str(self.folder / "new.qcow2"))
        window.make()
        self.assertTrue(window.maker.process.waitForFinished(20000))
        self.app.processEvents()
        self.assertEqual(window.result(), 1)
        self.assertEqual(window.maker.output, str(self.folder / "new.qcow2"))

    def test_guides(self):
        """All pictures of the models exist, and names cannot leave the
        folder"""
        for board in machines.load_boards()[0].values():
            for entry in (board, *board["storage"]):
                for picture in entry.get("guide", {}).get("pictures", []):
                    self.assertTrue(machines.picture_path(picture["file"]),
                                    picture["file"])
        self.assertIsNone(machines.picture_path("../volvo-spa-ihu.json"))

    def test_missing_flash(self):
        library = machines.Library()
        machine = machines.Machine("a", "A", "volvo-spa-ihu")
        with self.assertRaisesRegex(machines.SetupError, "QSPI flash"):
            machines.prepare(library, machine)


class EngineTests(Folder):
    @unittest.skipUnless(engine.WINDOWS, "Windows only")
    def test_choice(self):
        with mock.patch.object(engine, "FOLDER", self.folder):
            self.assertFalse(engine.native({}))         # Not built
            (self.folder / "qemu-system-arm.exe").touch()
            self.assertTrue(engine.native({}))
            self.assertFalse(engine.native({"engine": "wsl"}))
            self.assertEqual(engine.build_folder({}), str(self.folder))

    def test_new_disk(self):
        import make_hdd
        output = io.BytesIO()
        disk = make_hdd.Qcow2(output)
        disk.truncate(3 << 30)
        for position, data in ((0, b"start"), (0xFFFE, b"across"),
                               ((3 << 30) - 4, b"last"), (1, b"T")):
            disk.seek(position)
            disk.write(data)
        disk.finish()
        file = output.getvalue()
        size, = struct.unpack_from(">Q", file, 24)
        count, first = struct.unpack_from(">IQ", file, 36)
        self.assertEqual((size, count), (3 << 30, 6))

        def read(position, length):
            table, = struct.unpack_from(
                ">Q", file, first + (position >> 29) * 8)
            place, = struct.unpack_from(
                ">Q", file, (table & ~(1 << 63)) +
                (position >> 16 & 0x1FFF) * 8)
            place = (place & ~(1 << 63)) + (position & 0xFFFF)
            return file[place:place + length]
        self.assertEqual(read(0, 5), b"sTart")
        self.assertEqual(read(0xFFFE, 2) + read(0x10000, 4), b"across")
        self.assertEqual(read((3 << 30) - 4, 4), b"last")

    def test_dummy_map(self):
        """Every file that a database of the map names is there"""
        import make_map
        for market in make_map.MARKETS:
            root = make_map.make(self.folder, market)
            self.assertIn(b"PARAM3=PARAM3.ME\r\n",
                          (root / "DBINFO.ME").read_bytes())
            seen = 0
            for path, table in ((root / "ROOT.NDS", "productDbTable"),
                                *((p, "urBuildingBlockVersionTable")
                                  for p in root.rglob("PRODUCT.NDS"))):
                database = sqlite3.connect(path)
                for uri, in database.execute(f"SELECT uri FROM {table}"):
                    self.assertTrue((path.parent / uri).is_file(), uri)
                    seen += 1
                database.close()
            self.assertEqual(seen, 1 + 2 * len(make_map.FILES))

    def test_dummy_map_drawing(self):
        """The parts of PARAM3.ME follow each other up to its end"""
        import make_map
        data = make_map.drawing()
        header, *parts = struct.unpack_from(">H10I", data)
        at = header
        for offset, size in zip(parts[::2], parts[1::2]):
            if size:
                self.assertEqual(offset, at)
                at += size
        self.assertEqual(at * 2, len(data))


class ChangesTests(Folder):
    """Where the IHU's writes go"""

    def setUp(self):
        super().setUp()
        self.dump = self.write("emmc", bytes(4096))
        self.notes = []
        for name, value in (("local_path", lambda path: path),
                            ("CHANGES", str(self.folder / "changes"))):
            patch = mock.patch.object(bridge, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def option(self, **request):
        b = bridge.Bridge(request, str(self.folder))
        b.tell = lambda note: self.notes.append(note)
        return b.drive_option({"name": "emmc", "interface": "sd",
                               "path": self.dump, "format": "raw"})

    def layers(self):
        return sorted((self.folder / "changes").glob("*/*"))

    def test_disk_image_in_pieces(self):
        """As CoconutDumper writes it: qcow2, cut to fit on FAT32"""
        whole = self.folder / "whole"
        bridge.make_layer(str(whole), 1 << 30)
        data = whole.read_bytes()
        half = len(data) // 2
        first = self.write("DISK.qcow2.000", data[:half])
        second = self.write("DISK.qcow2.001", data[half:])
        info = images.identify(first)
        self.assertEqual((info.kind, info.size, info.problem),
                         ("hdd", 1 << 30, ""))
        b = bridge.Bridge({"changes": "a"}, str(self.folder))
        b.tell = lambda note: self.notes.append(note)
        option = b.drive_option({
            "name": "hdd", "interface": "ide", "path": first,
            "format": "qcow2", "extents": [
                {"path": p, "offset": 0, "bytes": half}
                for p in (first, second)]})
        self.assertIn("backing.driver=qcow2,backing.file.driver=vmdk,"
                      "backing.file.file.driver=file", option)
        layer, = self.layers()
        self.assertEqual(
            struct.unpack_from(">Q", layer.read_bytes(), 24)[0], 1 << 30)
        os.remove(second)
        Path(first).write_bytes(data[:1 << 16])
        self.assertIn("Incomplete", images.identify(first).problem)

    def test_kept(self):
        first = self.option(changes="a")
        self.assertNotIn("snapshot", first)
        layer, = self.layers()
        data = layer.read_bytes()
        self.assertEqual(data[:4], b"QFI\xfb")
        self.assertEqual(struct.unpack_from(">Q", data, 24)[0], 4096)
        layer.write_bytes(data + b"written")
        self.assertEqual(self.option(changes="a"), first)
        self.assertTrue(layer.read_bytes().endswith(b"written"))
        self.assertEqual(self.option(changes="a", read_only=True),
                         first + ",snapshot=on")
        self.assertEqual(self.notes, [])

    def test_other_dump(self):
        """Changes are not applied to a disk they were not made to"""
        first = self.option(changes="a")
        self.write("emmc", b"1" + bytes(4095))
        self.assertNotEqual(self.option(changes="a"), first)
        self.assertEqual(len(self.notes), 1)
        self.assertEqual(len(self.layers()), 2)
        self.write("emmc", bytes(4096))
        self.assertEqual(self.option(changes="a"), first)

    def test_read_only_leaves_nothing(self):
        self.assertIn("snapshot=on", self.option(changes="a", read_only=True))
        self.assertEqual(self.layers(), [])

    def test_names(self):
        for name in ("", "..", "a/b"):
            with self.assertRaises(bridge.StartError):
                bridge.changes_folder(name)
        library = machines.Library()
        machine = machines.Machine("a", "A", "volvo-spa-ihu")
        self.assertRegex(library.changes(machine), r"^a-[0-9a-f]{8}$")
        self.assertFalse(machine.read_only)

    def qcow2(self, path, names):
        """A file with a table as QEMU writes it"""
        header = bytearray(104)
        struct.pack_into(">IQ", header, 60, len(names), 104)
        table = b""
        for i, name in enumerate(names):
            entry = struct.pack(">QIHHIIQII", 0, 0, 1, len(name.encode()),
                                1000 + i, 0, 0, 0, 24) + struct.pack(">3Q", 5 << 32, 0, 0)
            entry += b"%d" % (i + 1) + name.encode()
            table += entry + bytes(-len(entry) % 8)
        self.write(path, bytes(header) + table)

    def test_snapshots(self):
        self.assertEqual(bridge.list_snapshots(str(self.folder / "no")), [])
        self.qcow2("c/emmc-old.qcow2", [])
        os.utime(self.folder / "c/emmc-old.qcow2", (1, 1))
        self.qcow2("c/emmc-new.qcow2", ["one", "zwölf", "only here"])
        self.qcow2("c/qspi-1.qcow2", ["one", "zwölf"])
        folder = str(self.folder / "c")
        bridge.keep_details(folder, "one", {"a": 1})
        self.assertEqual(bridge.list_snapshots(folder), [
            {"name": "zwölf", "time": 1001, "size": 5 << 32, "details": {}},
            {"name": "one", "time": 1000, "size": 5 << 32,
             "details": {"a": 1}}])
        self.option(changes="a")        # A new file has none
        self.assertEqual(bridge.snapshot_table(self.layers()[0]), {})


class RfbTests(unittest.TestCase):
    def test_session_in_any_pieces(self):
        pixels = [os.urandom(4 * 3 * 4), os.urandom(2 * 1 * 4)]
        stream = (b"RFB 003.008\n\1\1" + bytes(4) +
                  struct.pack(">HH16xI", 4, 3, 2) + b"ab" +
                  struct.pack(">BxHHHHHi", 0, 1, 0, 0, 4, 3, 0) + pixels[0] +
                  struct.pack(">BxHHHHHi", 0, 1, 1, 2, 2, 1, 0) + pixels[1])
        want = bytearray(pixels[0])
        want[36:44] = pixels[1]
        for size in (1, 7, len(stream)):
            sent, updates = [], []
            rfb = Rfb(sent.append, lambda *_: None, lambda: updates.append(1))
            for i in range(0, len(stream), size):
                rfb.feed(stream[i:i + size])
            self.assertEqual(rfb.pixels, want)
            self.assertEqual(len(updates), 2)
            self.assertEqual(sent[-1][:2], b"\3\1")
        rfb.feed(struct.pack(">BxHHHHHi", 0, 1, 0, 0, 8, 2, -223))
        self.assertEqual((rfb.width, rfb.height, len(rfb.pixels)), (8, 2, 64))
        self.assertEqual(sent[-1][:2], b"\3\0")

        rfb.watch(False)
        sent.clear()
        rfb.stay_awake(1e9)
        rfb.feed(struct.pack(">BxHHHHHi", 0, 1, 0, 0, 1, 1, 0) + bytes(4))
        self.assertEqual(sent, [])
        rfb.watch(True)
        rfb.watch(True)
        self.assertEqual([m[:2] for m in sent], [b"\3\1"])


MANIFEST = """[Common]
PackageID = 0x000000f4 ; its number
ApplicationVersion = 7
ApplicationName = "An app"
ViewProcessName = "App.exe"
IconPath = "art\\icon.png"
[ApplicationNameDUTCH]
ApplicationName = "Een app"
"""


class PackageTest(Folder):
    def zip(self, files):
        path = self.folder / "app.zip"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for name, data in files.items():
                z.writestr(name, data)
        return path

    def test_zip_with_a_folder(self):
        data = MANIFEST.encode("utf-16")
        found, = package.load(self.zip({
            "x/ManifestFile.ini": data, "x/App.exe": b"MZ",
            "x/art/icon.png": b"i", "x/old.vbf": b"v", "readme.txt": b"r"}))
        self.assertEqual((found.id, found.name, found.version, found.program),
                         ("0x000000F4", "An app", "7", "App.exe"))
        with zipfile.ZipFile(io.BytesIO(found.archive())) as z:
            self.assertEqual(z.namelist(), ["App.exe", "ManifestFile.ini",
                                            "art/", "art/icon.png"])
            self.assertEqual(z.read("ManifestFile.ini"), data)

    def test_folder(self):
        for name, data in (("ManifestFile.ini", MANIFEST.encode()),
                           ("App.exe", b"MZ"), ("art/icon.png", b"i")):
            self.write(name, data)
        self.assertTrue(package.is_package(self.folder))
        self.assertEqual(package.load(self.folder)[0].id, "0x000000F4")

    def test_several_and_broken(self):
        one = {"ManifestFile.ini": MANIFEST, "App.exe": "", "art/icon.png": ""}
        self.assertEqual(len(package.load(self.zip(
            {f"{top}/{name}": data for top in "ab"
             for name, data in one.items()}))), 2)
        for change in ({"ManifestFile.ini": MANIFEST.replace("0x", "")},
                       {"ManifestFile.ini": "[Common]"},
                       {"b\u00e9.txt": ""}):
            with self.assertRaises(package.PackageError):
                package.load(self.zip({**one, **change}))
        del one["art/icon.png"]
        with self.assertRaisesRegex(package.PackageError, "icon.png"):
            package.load(self.zip(one))


class AgentTest(Folder):
    """With a guest that is played by the test"""

    def setUp(self):
        super().setUp()
        self.sent, self.lines, self.notes = [], [], []
        self.agent = agent.Agent(self.sent.append)
        self.agent.printed.connect(self.lines.append)
        self.agent.note.connect(self.notes.append)
        self.event(agent.EV_HELLO, agent.u32(1))

    def event(self, kind, data):
        self.agent.feed(agent.HEAD.pack(len(data), 0, kind) + data)

    def answer(self, code=0, data=b""):
        """Reply to the last request, in two pieces, and return it"""
        size, name, operation = agent.HEAD.unpack_from(self.sent[-1])
        body = self.sent[-1][agent.HEAD.size:]
        self.assertEqual(size, len(body))
        reply = agent.HEAD.pack(len(data), name, code) + data
        self.agent.feed(reply[:5])
        self.agent.feed(reply[5:])
        return operation, body

    def test_run(self):
        exe = bytearray(512)
        exe[:2], exe[60], exe[128:132] = b"MZ", 128, b"PE\0\0"
        struct.pack_into("<H", exe, 132, 0x1c2)
        struct.pack_into("<H", exe, 128 + 92, 9)
        path = self.write("a.exe", bytes(exe))
        self.assertIsNone(agent.program_problem(path))
        program, files = agent.selection([path])
        self.assertTrue(self.agent.run(files, program, "x y"))
        done = [self.answer()[0] for _ in range(6)]
        self.assertEqual(done, [agent.MKDIR] * 3 + [agent.WRITE] +
                         [agent.MKDIR] * 2)
        # What it prints may arrive before the answer that it was started
        self.event(agent.EV_DEBUG, agent.u32(5) + agent.text("hi\nthe"))
        self.assertEqual(self.answer(0, agent.u32(5))[0], agent.RUN)
        self.assertFalse(self.agent.busy)
        self.event(agent.EV_CRASH, agent.u32(5, 0xc0000005, 0x11028, 0x10000,
                                             4))
        self.event(agent.EV_EXIT, agent.u32(5, 1))
        self.assertEqual(self.lines, [
            "[a.exe] hi", "[Coconut] a.exe is running", "[a.exe] the",
            "[a.exe] Crashed: access violation at address 0x00000004, in the "
            "instruction at 0x00011028 (a.exe+0x1028)", "[a.exe] Crashed"])
        self.assertEqual(self.agent.programs, {})

    def test_android_auto(self):
        board = {"memory": "M", "lock": "L", "configuration": 8, "byte": 2,
                 "on": [3, 4]}
        machine = machines.Machine("a", "A", "b", android_auto=True)
        library = mock.Mock(boards={"b": {"android_auto": board}})
        session = QObject()
        session.machine, session.library = machine, library
        session.agent, session.add_line = self.agent, self.lines.append
        option = android_auto.AndroidAuto(session)
        where = agent.text("M") + agent.text("L")

        def step(value, code=0):
            option.look()
            return self.answer(code, bytes([1, 0, value]))
        option.begin()
        self.assertEqual(step(2, 2), (agent.SHARED, where + agent.u32(8, 3)))
        step(2)
        self.assertEqual(self.answer(0, b"\2"),
                         (agent.SHARED, where + agent.u32(10, 1) + b"\4"))
        self.assertEqual(machine.car_android_auto, 2)
        library.save.assert_called_once_with(machine)
        # The value of the car is put back, also after a restart
        step(4)
        self.assertEqual(self.sent[-1][-4:], agent.u32(3))
        machine.android_auto = False
        option.begin()
        step(4)
        self.assertEqual(self.answer(0, b"\4")[1][-1:], b"\2")
        self.assertEqual(self.lines, ["[Coconut] Android Auto is on",
                                      "[Coconut] Android Auto is off, as in "
                                      "the car"])
        for _ in range(android_auto.STEADY):
            step(2)
        self.assertFalse(option.timer.isActive())
        # Nothing is asked of an IHU that never had it on
        machine.car_android_auto = 0
        option.begin()
        self.assertFalse(option.timer.isActive())

    def test_first_app_is_installed_again(self):
        """The home screen does not show the first app since power on"""
        item = mock.Mock(id="0x000000F4", version="7")
        item.name = "An app"
        guest, asked = self.agent, []

        def done(result=None):
            yield agent.WAIT, 0
            return result

        def ask(kind, name, archive):
            asked.append(kind)
            line = {agent.INSTALL: agent.ADDED if guest.page else agent.FIRST,
                    agent.REMOVE: agent.PAGE + "APP_PANE_ONE Del"}[kind]
            guest.watch(f"PID:1 #[HMI:1] {line} m_FirstUpdate[0]")
            return done()
        with mock.patch.multiple(
                guest, processes=lambda: done({"qtarbiter.exe"}),
                copy=lambda files: done(), ask_arbiter=ask,
                install_archive=lambda *_: ask(agent.INSTALL, *_[:2]),
                exists=lambda path: done(
                    path == agent.QT or asked[-1:] == [agent.INSTALL])):
            for _ in guest.install_package(item):
                pass
            self.assertEqual(asked, [agent.INSTALL, agent.REMOVE,
                                     agent.INSTALL])
            for _ in guest.install_package(item):
                pass
        self.assertEqual(len(asked), 4)
        self.assertEqual(self.lines,
                         ["[An app] Installed as 0x000000F4, version 7"] * 2)

    def test_failure_ends_the_work(self):
        path = self.write("ManifestFile.ini", b"")
        self.assertIsNotNone(agent.program_problem(path))
        with self.assertRaises(agent.AgentError):
            agent.selection([path])
        self.agent.work("Copying", self.agent.copy([(path, "\\a\\b")]))
        self.answer()
        self.answer(112)
        self.assertEqual(self.notes, ["Copying failed: b: there is no space "
                                      "left (error 112)"])
        self.assertFalse(self.agent.busy)


class UsbTests(Folder):
    """One port, and writing only to what is not a dump"""

    def setUp(self):
        super().setUp()
        library = machines.Library()
        self.dump = str(self.write("used.bin", bytes(4096)))
        library.machines = [machines.Machine(
            "x", "X", "volvo-spa-ihu", {"hdd": {"path": self.dump}})]
        self.session = session.Session(library, library.machines[0])
        self.sent, self.notes = [], []
        self.session.note.connect(self.notes.append)
        self.session.execute = lambda command, reply=None, **a: \
            self.sent.append((command, reply, a))
        self.session.control = lambda id, path: \
            self.session.replies.pop(id)({"path": "/a,b.img"})

    def plug(self, path, read_only=False):
        """Returns the option of the drive"""
        self.sent.clear()
        self.session.insert_usb(path, read_only)
        if not self.sent:
            return None
        _, reply, arguments = self.sent[-1]
        reply("OK\r\n", None)
        return arguments["command-line"]

    def test_one_writable_stick(self):
        stick = str(self.write("stick.img", bytes(4096)))
        option = self.plug(stick)
        self.assertIn("readonly=off", option)
        self.assertIn("file=/a,,b.img", option)
        self.assertNotIn("snapshot", option)
        self.assertIsNone(self.plug(stick))         # still busy

    def test_second_after_unplugging(self):
        stick = str(self.write("stick.img", bytes(4096)))
        self.plug(stick, True)
        command, reply, arguments = self.sent[-1]
        self.assertEqual((command, arguments["port"]), ("device_add", "1"))
        reply({}, None)
        self.assertEqual(list(self.session.usb.values()),
                         ["stick.img (read-only)"])
        self.assertIsNone(self.plug(stick))
        self.assertIn("only one USB port", self.notes[-1])
        self.session.receive_qmp({"event": "DEVICE_DELETED",
                                  "data": {"device": arguments["id"]}})
        self.assertIn("readonly=on", self.plug(stick, True))

    def test_dumps_stay_as_they_are(self):
        self.assertIn("readonly=on", self.plug(self.dump))
        self.sent[-1][1]({}, None)
        self.assertIn("dump of an IHU", self.notes[-1])

    def test_failure_frees_port_and_file(self):
        stick = str(self.write("stick.img", bytes(4096)))
        self.plug(stick)
        self.sent[-1][1](None, "no")
        self.assertIn("drive_del", self.sent[-1][2]["command-line"])
        self.assertIsNotNone(self.plug(stick))

    LIST = ("  Bus 1, Addr 3, Port 4.2, Speed 480 Mb/s\r\n"
            "    Class 00: USB device 1234:5678, Phone\r\n"
            "  Bus 2, Addr 1, Port -, Speed 12 Mb/s\r\n"
            "    Class 00: USB device 0001:0002\r\n"
            "  Bus 2, Addr 5, Port 1, Speed 12 Mb/s\r\n"
            "    Class ff: USB device abcd:0002\r\n")
    USBDK_LIST = ("  Bus 3, Addr 2, Port 6, Speed 480 Mb/s, UsbDk\r\n"
                  "    Class 00: USB device 1234:5678\r\n"
                  "  Bus 3, Addr 4, Port 7, Speed 12 Mb/s, UsbDk\r\n"
                  "    Class ff: USB device abcd:0002\r\n")

    def devices(self, native=False, usbdk=False):
        found = []
        known = {(0x1234, 0x5678): ("Pixel", "usbccgp"),
                 (0xabcd, 2): ("", "WinUSB")}
        with mock.patch.object(session.engine, "native",
                               return_value=native), \
                mock.patch.object(usb, "windows_devices",
                                  return_value=known):
            self.session.list_usb(found.extend)
            self.sent[-1][1](self.LIST + (self.USBDK_LIST if usbdk else ""),
                             None)
        return found

    def test_devices_of_the_computer(self):
        phone, other = self.devices()       # with QEMU in WSL
        self.assertEqual((phone.title, phone.bus, phone.port),
                         ("Phone", 1, "4.2"))
        self.assertEqual(other.title, "USB device abcd:0002")
        self.assertFalse(phone.needs_usbdk or other.needs_usbdk)
        phone, other = self.devices(native=True)
        self.assertEqual(phone.title, "Pixel")
        self.assertTrue(phone.needs_usbdk)
        self.assertFalse(other.needs_usbdk)
        other, phone = self.devices(native=True, usbdk=True)
        self.assertFalse(phone.needs_usbdk)
        self.assertEqual((phone.usbdk, phone.bus, phone.port), (True, 3, "6"))
        # What has the WinUSB driver is used without UsbDk
        self.assertEqual((other.usbdk, other.bus, other.port), (False, 2, "1"))

    def test_plug_in_a_device(self):
        phone, _ = self.devices()
        self.session.insert_usb_device(phone)
        command, reply, arguments = self.sent[-1]
        self.assertEqual((command, arguments["driver"], arguments["hostbus"],
                          arguments["hostport"], arguments["port"]),
                         ("device_add", "usb-host", 1, "4.2", "1"))
        self.session.insert_usb_device(phone)
        self.assertIn("only one USB port", self.notes[-1])
        reply({}, None)
        self.sent[-1][1](True, None)
        self.assertEqual(self.session.usb, {arguments["id"]: "Phone"})

    def test_way_to_a_device_on_windows(self):
        other, _ = self.devices(native=True, usbdk=True)
        with mock.patch.object(session.engine, "native", return_value=True):
            self.session.insert_usb_device(other)
        self.assertIs(self.sent[-1][2]["usbdk"], False)

    def test_device_that_does_not_open(self):
        phone, _ = self.devices()
        self.session.insert_usb_device(phone)
        name = self.sent[-1][2]["id"]
        self.sent[-1][1]({}, None)
        self.sent[-1][1](False, None)
        self.assertEqual(self.sent[-1][0], "device_del")
        self.assertEqual(self.sent[-1][2], {"id": name})
        self.assertFalse(self.session.usb or self.session.usb_busy)


class ShutdownTests(Folder):
    """Switching off lets the IHU save its data first, if it can"""

    def setUp(self):
        super().setUp()
        self.session = session.Session(machines.Library(), machines.Machine(
            "x", "X", "volvo-spa-ihu", {}))
        self.sent = []
        self.session.execute = lambda command, *_, **__: \
            self.sent.append(command)
        self.session.qmp_ready = True
        self.session.set_state(session.RUNNING)

    def ready(self):
        self.session.append_log("HMI_SEQ Shutdown Seq Guard End[flg:00]\n")

    def test_asks_first_and_cuts_the_power_second(self):
        self.ready()
        self.session.stop()
        self.assertEqual(self.sent, ["system_powerdown"])
        self.assertTrue(self.session.shutting_down)
        self.session.stop()
        self.assertEqual(self.sent, ["system_powerdown", "quit"])
        self.session.stop()
        self.assertEqual(len(self.sent), 2)

    def test_cuts_the_power_if_it_takes_too_long(self):
        self.ready()
        notes = []
        self.session.note.connect(notes.append)
        self.session.stop()
        self.session.kill()
        self.assertEqual(self.sent, ["system_powerdown", "quit"])
        self.assertEqual(len(notes), 1)

    def test_does_not_wait_without_a_reason(self):
        self.session.stop()             # Still starting
        self.assertEqual(self.sent, ["quit"])
        self.session.set_state(session.RUNNING)
        self.ready()
        self.session.machine.read_only = True
        self.session.stop()
        self.assertEqual(self.sent, ["quit", "quit"])

    def test_a_paused_one_continues_to_shut_down(self):
        self.ready()
        self.session.set_state(session.PAUSED)
        self.session.stop()
        self.assertEqual(self.sent, ["cont", "system_powerdown"])


class PanelTests(Folder):
    def test_tabs(self):
        app = QApplication.instance() or QApplication([])
        other = QWidget()
        other.name, other.title = "other", "Other"
        other.restyle = lambda: None
        other.show_session = mock.Mock()
        side = panel.SidePanel(log.LogPage(), other)
        self.assertEqual(side.current, "log")
        side.open("other")
        self.assertIs(side.stack.currentWidget(), other)
        side.open("from a newer version")
        self.assertEqual(side.current, "other")
        side.show_session(None)
        other.show_session.assert_called_once_with(None)
        self.assertTrue(app)

    def test_shortcut(self):
        """It opens a page, and hides the panel when that is open already"""
        app = QApplication.instance() or QApplication([])
        library = machines.Library()
        library.save(machines.Machine("x", "X", "volvo-spa-ihu"))
        main = window.Window(library)
        main.session.log.append("line")
        main.refresh()
        for wanted in (False, True):
            main.toggle_page("log")
            self.assertEqual(main.panel_button.isChecked(), wanted)
            self.assertEqual(main.panel_holder.isHidden(), not wanted)
        # The debugger is a window of its own, which ends with this one
        main.debugger_button.click()
        self.assertTrue(main.debugger.isVisible())
        main.debugger.close()
        self.assertFalse(main.debugger_button.isChecked())
        main.session.debugger.hit.emit()
        self.assertTrue(main.debugger.isVisible())
        main.close()
        self.assertFalse(main.debugger.isVisible())
        self.assertTrue(library.settings["panel"])
        self.assertTrue(app)


class FullStartTests(Folder):
    def setUp(self):
        super().setUp()
        self.session = session.Session(machines.Library(), machines.Machine(
            "x", "X", "volvo-spa-ihu", {}, full_start=True))
        self.sent = []
        self.session.send = lambda channel, data: self.sent.append(
            (channel, data))

    def test_asks_until_the_bootloader_answers(self):
        self.session.connected({"running": True}, None)
        self.assertTrue(self.session.full_start.isActive())
        self.session.ask_full_start()
        self.assertIn((bridge.SERIAL, session.FULL_START), self.sent)
        self.session.append_log("t1: loading flag\n")
        self.assertFalse(self.session.full_start.isActive())
        self.session.receive_qmp({"event": "RESET"})
        self.assertTrue(self.session.full_start.isActive())

    def test_gives_up(self):
        self.session.begin_full_start()
        self.session.full_start_until = 0
        self.session.ask_full_start()
        self.assertFalse(self.session.full_start.isActive())
        self.assertEqual(self.sent, [])

    def test_only_if_wanted(self):
        self.session.machine.full_start = False
        self.session.connected({"running": True}, None)
        self.assertFalse(self.session.full_start.isActive())


class WelcomeTests(Folder):
    """The first start"""

    def setUp(self):
        super().setUp()
        self.app = QApplication.instance() or QApplication([])
        self.addCleanup(self.app.setStyleSheet, self.app.styleSheet())
        self.addCleanup(self.app.setPalette, self.app.palette())
        self.addCleanup(style.choose, "system")
        patch = mock.patch.object(welcome, "find_qemu", lambda _: [
            ("Windows", {"engine": "windows"}),
            ("WSL (Test)", {"engine": "wsl", "wsl": "Test"})])
        patch.start()
        self.addCleanup(patch.stop)
        self.library = machines.Library()
        self.main = window.Window(self.library)
        self.addCleanup(self.main.close)

    def dialog(self):
        dialog = welcome.Welcome(self.library, self.main.change_appearance)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_settings(self):
        dialog = self.dialog()
        self.assertTrue(dialog.foot.isHidden())
        dialog.hello.start.click()
        page = dialog.settings
        end = time.monotonic() + 5
        while page.task and time.monotonic() < end:
            self.app.processEvents()
        self.assertEqual(page.qemu.count(), 2)
        page.qemu.setCurrentIndex(1)
        with mock.patch.object(engine, "native", lambda s: True):
            page.store()
        self.assertEqual((self.library.settings["engine"],
                          self.library.settings["wsl"]), ("wsl", "Test"))
        page.appearance.setCurrentIndex(page.appearance.findData("dark"))
        self.assertEqual(style.chosen, "dark")
        self.assertTrue(self.main.appearances["dark"].isChecked())
        page.show_found([], "")
        self.assertFalse(page.buttons.isHidden())

    def test_tutorial(self):
        dialog = self.dialog()
        dialog.go(2)
        for _ in dialog.steps:
            dialog.next.click()
            step = dialog.stack.currentWidget()
            self.assertIn(step, dialog.steps)
        self.assertIs(step, dialog.steps[-1])
        with mock.patch.object(welcome.QFileDialog, "getExistingDirectory",
                               lambda *_: str(self.folder)):
            dialog.next.click()
        self.assertEqual((dialog.result(), dialog.folder),
                         (1, str(self.folder)))

    def test_with_dumps(self):
        dialog = self.dialog()
        dialog.go(2)
        dialog.question.ready.click()
        dialog.next.click()
        self.assertEqual((dialog.result(), dialog.folder), (1, ""))

    def test_pictures_exist(self):
        for board in self.library.boards.values():
            for step in board["guide"]["dump"]:
                for picture in step.get("pictures", []):
                    self.assertTrue(machines.picture_path(picture["file"]),
                                    picture["file"])

    def test_only_once(self):
        shown = []
        with mock.patch.object(welcome.Welcome, "exec",
                               lambda _: shown.append(1) or 0):
            self.main.welcome()
            self.main.welcome()
        self.assertEqual(len(shown), 1)
        self.assertTrue(machines.Library().settings["welcomed"])


class AppearanceTests(Folder):
    def test_choice(self):
        app = QApplication.instance() or QApplication([])
        self.addCleanup(app.setStyleSheet, app.styleSheet())
        self.addCleanup(app.setPalette, app.palette())
        self.addCleanup(style.choose, "system")
        main = window.Window(machines.Library())
        system, light, dark = main.appearance_menu.actions()
        self.assertTrue(system.isChecked())
        for action, name, colours in ((dark, "dark", style.DARK),
                                      (light, "light", style.LIGHT)):
            action.trigger()
            self.assertIs(style.colours(), colours)
            self.assertIn(colours["window"], app.styleSheet())
            self.assertEqual(machines.Library().settings["appearance"], name)
        system.trigger()
        self.assertEqual(style.chosen, "system")
        style.choose("from a newer version")
        self.assertEqual(style.chosen, "system")
        main.close()


class SnapshotSessionTests(Folder):
    """With a QEMU that is played by the test"""

    def setUp(self):
        super().setUp()
        self.session = session.Session(machines.Library(), machines.Machine(
            "x", "X", "volvo-spa-ihu", {}))
        self.sent, self.notes, self.kept = [], [], None
        self.failure = None
        self.session.execute = self.execute
        self.session.control = self.control
        self.session.note.connect(self.notes.append)
        self.session.qmp_ready = True
        self.session.set_state(session.RUNNING)

    def execute(self, command, reply=None, **arguments):
        self.sent.append(command)
        result = {"query-block": [
            {"inserted": {"node-name": "a", "drv": "qcow2", "ro": False}},
            {"inserted": {"node-name": "b", "drv": "raw", "ro": False}}, {}],
            "query-jobs": [{"id": i, "status": "concluded",
                            **({"error": self.failure} if self.failure
                               else {})} for i in self.session.jobs]}
        if command in ("stop", "cont"):
            self.session.receive_qmp({"event": {"stop": "STOP",
                                                "cont": "RESUME"}[command]})
        if reply:
            reply(result.get(command, {}), None)
        if command.startswith("snapshot-"):
            self.assertEqual(arguments["devices"], ["a"])
            self.assertTrue(self.session.task)
            self.session.receive_qmp({
                "event": "JOB_STATUS_CHANGE", "data": {
                    "id": arguments["job-id"], "status": "concluded"}})

    def control(self, **message):
        self.kept = json.loads(json.dumps(message["details"]))
        self.session.replies.pop(message["id"])({})

    def test_save_and_load(self):
        guest = self.session.agent
        guest.ready = True
        guest.buffer += b"abc"
        guest.programs[7] = agent.Program(7, "\\a.exe")
        self.session.can_shut_down = True
        self.session.save_snapshot("one")
        self.assertEqual(self.sent[-1], "cont")
        self.assertEqual(self.session.state, session.RUNNING)
        self.assertEqual(self.session.task, "")
        guest.reset()
        self.session.can_shut_down = False
        entry = {"name": "one", "details": self.kept}
        self.assertEqual(self.session.snapshot_mismatch(entry), "")
        older = copy.deepcopy(entry)
        older["details"]["setup"][2].pop("camera")
        self.assertEqual(self.session.snapshot_mismatch(older), "")
        self.session.load_snapshot(entry)
        self.assertTrue(guest.ready and self.session.can_shut_down)
        self.assertEqual(guest.buffer, b"abc")
        self.assertEqual(guest.programs[7].name, "a.exe")
        self.session.machine.agent = not self.session.machine.agent
        self.assertIn("setup", self.session.snapshot_mismatch(entry))

    def test_a_paused_one_stays_paused(self):
        self.session.set_state(session.PAUSED)
        self.session.save_snapshot("one")
        self.assertNotIn("cont", self.sent)

    def test_failures(self):
        self.failure = "no space"
        self.session.save_snapshot("one")
        self.assertIn("no space", self.notes[0])
        self.assertEqual(self.sent[-1], "cont")
        self.session.load_snapshot({"name": "one", "details": {}})
        self.assertEqual(self.sent[-1], "quit")
        self.session.finish("")
        self.assertEqual(self.session.state, session.FAILED)
        self.assertIn("no space", self.session.error)

    def test_switching_off_waits_for_it(self):
        self.session.task = "Saving"
        self.session.stop()
        self.assertEqual(self.sent, [])
        self.session.end_task(True)
        self.assertEqual(self.sent, ["cont", "quit"])

    def test_obstacles(self):
        self.assertEqual(self.session.snapshot_obstacle(), "")
        self.session.usb["usb1"] = "stick"
        self.assertIn("USB", self.session.snapshot_obstacle())
        self.session.machine.read_only = True
        self.assertIn("read-only", self.session.snapshot_obstacle())


class ButtonTests(Folder):
    """The IHU's buttons below its screen"""

    def setUp(self):
        super().setUp()
        self.app = QApplication.instance() or QApplication([])
        self.session = session.Session(machines.Library(), machines.Machine(
            "x", "X", "volvo-spa-ihu", {}))
        self.sent = []
        self.session.execute = lambda command, *_, **arguments: \
            self.sent.append((command, arguments))
        self.view = ScreenView(self.session, 0)
        self.addCleanup(self.view.deleteLater)

    def test_is_held_as_long_as_the_mouse(self):
        button = self.view.button
        button.setEnabled(True)
        QTest.mousePress(button, Qt.MouseButton.LeftButton)
        QTest.mouseRelease(button, Qt.MouseButton.LeftButton)
        events = [arguments["events"][0]["data"] for _, arguments in self.sent]
        self.assertEqual([e["down"] for e in events], [True, False])
        self.assertEqual(events[0]["key"], {"type": "qcode", "data": "home"})

    def test_is_off_until_the_screen_is_on(self):
        self.session.set_state(session.RUNNING)
        self.assertFalse(self.view.button.isEnabled())

    def test_is_below_the_picture(self):
        for size in ((900, 500), (400, 900)):
            self.view.resize(*size)
            self.view.resizeEvent(None)
            place = self.view.button.geometry()
            self.assertGreater(place.top(), self.view.area().bottom())
            self.assertLessEqual(place.bottom(), self.view.height())


class DebugBoardTests(Folder):
    def setUp(self):
        super().setUp()
        self.app = QApplication.instance() or QApplication([])
        self.session = session.Session(machines.Library(), machines.Machine(
            "x", "X", "volvo-spa-ihu", {}))
        self.sent, self.typed = [], []
        self.session.execute = lambda command, reply=None, **arguments: \
            self.sent.append((arguments["property"], arguments.get("value")))
        self.session.type_serial = self.typed.append
        self.page = debug.DebugPage()
        self.addCleanup(self.page.deleteLater)
        self.page.show_session(self.session)

    def test_is_only_added_when_connected(self):
        self.assertEqual(self.session.debug_arguments(), [])
        self.page.connect_box.click()
        self.page.switches[1].click()
        self.assertEqual(self.session.debug_arguments()[1::2], [
            "volvo-ihu-debug-board.connected=on",
            "volvo-ihu-debug-board.switches=2",
            "volvo-ihu-debug-board.force-button=off"])
        self.assertEqual(self.sent, [])         # It is off

    def test_changes_at_once_while_running(self):
        self.session.qmp_ready = True
        self.session.set_state(session.RUNNING)
        self.page.connect_box.click()
        self.page.force.click()
        self.assertEqual(self.sent[2], ("connected", True))
        self.assertEqual(self.sent[-1], ("force-button", True))
        self.assertTrue(machines.Library().machines[0].debug_board)

    def test_a_model_without_the_board(self):
        del self.session.board["debug_board"]
        self.page.show_session(None)
        self.page.show_session(self.session)
        self.assertEqual(self.page.stack.currentIndex(), 0)
        self.session.machine.debug_board = True
        self.assertEqual(self.session.debug_arguments(), [])

    def test_shows_the_debugger_and_types(self):
        self.session.set_state(session.RUNNING)
        self.session.append_log("before\nStart JITDebuggerDLL\n")
        self.assertFalse(self.page.command.isEnabled())
        self.session.append_log("crash\n\r:DBG: ")
        self.page.flush()
        self.assertEqual(self.page.view.toPlainText(),
                         "Start JITDebuggerDLL\ncrash")
        self.assertTrue(self.page.command.isEnabled())
        self.page.command.setText("HL")
        self.page.send_command()
        self.assertEqual(self.typed, ["HL\r"])
        self.session.append_log(
            "DM\r00 01\rPID:0ADB0054 TID:116800CE Other program\r\n\r:DBG: ")
        self.page.flush()
        self.assertEqual(self.page.view.toPlainText().split("\n")[2:],
                         [":DBG: DM", "00 01"])
        self.assertEqual(self.session.partial, ":DBG: ")
        self.assertTrue(self.page.command.isEnabled())
        self.session.started_at = 5             # The IHU was restarted
        self.session.changed.emit()
        self.assertFalse(self.page.command.isEnabled())


class CarTests(Folder):
    def setUp(self):
        super().setUp()
        self.app = QApplication.instance() or QApplication([])
        self.session = session.Session(machines.Library(), machines.Machine(
            "x", "X", "volvo-spa-ihu", {}))
        self.sent, self.error = [], None
        self.session.execute = self.execute
        self.page = car.CarPage()
        self.addCleanup(self.page.deleteLater)
        self.page.resize(360, 760)
        self.page.show()
        self.page.show_session(self.session)

    def execute(self, command, reply=None, **arguments):
        if command == "qom-set":
            self.assertEqual(arguments["path"], "/machine/car")
            self.sent.append((arguments["property"], arguments["value"]))
            reply({}, self.error)

    def run_it(self):
        self.session.set_state(session.STARTING)
        self.session.connected({"running": True}, None)

    def test_speed(self):
        self.run_it()
        meter = self.page.meter
        middle, radius = meter.place()
        QTest.mouseClick(meter, Qt.MouseButton.LeftButton,
                         pos=(middle - QPointF(0, radius / 2)).toPoint())
        self.assertEqual(self.sent, [("gear", car.DRIVE), ("speed", 125)])
        QTest.keyClick(meter, Qt.Key.Key_Up)
        self.assertEqual(self.sent[2:], [("speed", 126)])
        self.assertTrue(self.page.view.timer.isActive())
        self.page.gears.button(car.PARK).click()
        self.assertEqual(self.sent[3:], [("speed", 0), ("gear", car.PARK)])
        self.assertEqual(meter.speed, 0)
        self.assertFalse(self.page.view.timer.isActive())

    def test_ends_of_the_scale(self):
        meter = self.page.meter
        middle, _ = meter.place()
        for x, speed in ((-5, 0), (5, car.TOP_SPEED)):
            self.assertEqual(meter.speed_at(middle + QPointF(x, 50)), speed)

    def test_parts_of_the_picture(self):
        self.run_it()
        view = self.page.view
        for name, area, _ in view.PARTS:
            at = area.center()
            place = QPointF((at.x() - 60) * view.scale() + view.width() / 2,
                            at.y() * view.scale()).toPoint()
            QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=place)
            self.assertEqual(self.sent.pop(), (name, True))
            self.assertFalse(view.grab().isNull())  # It raises errors
            self.assertTrue(self.page.switches[name].isChecked())
            self.page.switches[name].click()
            self.assertEqual(self.sent.pop(), (name, False))

    def test_is_told_to_a_new_qemu(self):
        self.page.set("night", True)
        self.page.set("usage-mode", 4)
        self.assertEqual(self.sent, [])         # It is off
        self.run_it()
        self.assertEqual(self.sent, [("usage-mode", 4), ("night", True)])

    def test_qemu_or_model_without_it(self):
        self.error = "not found"
        self.run_it()
        self.page.drive(50)
        self.assertEqual(len(self.sent), 1)     # and no more after that
        self.assertFalse(self.page.controls.isEnabled())
        del self.session.board["car"]
        self.page.refresh()
        self.assertEqual(self.page.stack.currentIndex(), 0)


class DebuggerTests(Folder):
    def setUp(self):
        super().setUp()
        self.app = QApplication.instance() or QApplication([])
        self.session = session.Session(machines.Library(), machines.Machine(
            "x", "X", "volvo-spa-ihu", {}))
        self.lines, self.held = [], None
        self.contents = bytearray(range(256)) * 32      # from 0x40000000
        self.session.execute = self.execute
        self.page = debugger.DebuggerWindow()
        self.addCleanup(self.page.deleteLater)
        self.page.resize(420, 700)
        self.page.show()
        self.page.show_session(self.session)

    def execute(self, command, reply=None, **arguments):
        if command == "query-cpus-fast":
            reply([{}, {}], None)
            return
        line = arguments["command-line"]
        self.lines.append(line)
        if self.held is not None:
            self.held.append((reply, line))
        else:
            reply(self.answer(line), None)

    def answer(self, line):
        """Virtual 80000000 to 80001FFF is memory, 90000000 a device"""
        name, *rest = line.split()
        address = int(rest[-1], 16) if name != "info" else 0
        if name == "info":
            return "CPU#0\nR00=80000010 R01=00000001\r\nR15=8000beef\n" \
                   "PSR=6000001f -ZC- A S sys32\n"
        if name == "gva2gpa":
            if 0x80000000 <= address < 0x80002000:
                return f"gpa: {address - 0x40000000:#x}\r\n"
            return "gpa: 0xe6000000\n" if address == 0x90000000 \
                else "Unmapped\r\n"
        if name == "gpa2hva":
            return "Host virtual address for 0x40000000 (ram) is 0x7f\n" \
                if address >> 28 == 4 else "Memory at address is not RAM\n"
        count = int(rest[0][1:-2])
        if rest[0].endswith("w"):
            data = self.contents[address - 0x40000000:][:count * 4]
            return "\r\n".join(f"{address + i * 4:016x}: 0x{w:08x}"
                               for i, (w,) in enumerate(
                                   struct.iter_unpack("<I", data)))
        data = self.contents[address - 0x40000000:][:count]
        return "\r\n".join(
            f"{address + i:016x}:" + "".join(f" {b:#04x}"
                                            for b in data[i:i + 8])
            for i in range(0, count, 8)) + "\r\n"

    def run_it(self):
        self.session.qmp_ready = True
        self.session.set_state(session.RUNNING)
        self.page.ask()

    def test_addresses_and_values(self):
        for text, value in (("80000000", 0x80000000), ("0xFf", 255),
                            ("8000_0000", 0x80000000), ("", None),
                            ("xyz", None), ("-1", None), ("0x", None)):
            self.assertEqual(memory.parse_address(text), value)
        for kind, data, text in (
                ("8 bits", b"\xff", "255  (0xFF)"),
                ("32 bits, signed", b"\xfe\xff\xff\xff",
                 "-2  (0xFFFFFFFE)"),
                ("Float", struct.pack("<f", 1.5), "1.5"),
                ("Text", "Volvo\0x".encode("utf-16-le"), "“Volvo”")):
            self.assertEqual(memory.show_value(data, kind), text)

    def test_shows_and_marks_changes(self):
        self.run_it()
        self.assertEqual(self.page.core.count(), 2)
        self.assertEqual(self.page.registers["PC"], 0x8000BEEF)
        self.assertEqual(self.page.view.data[0x80000005], 5)
        self.assertEqual(self.page.view.changed_at, {})
        self.contents[5] = 99
        self.page.ask()
        self.assertEqual(list(self.page.view.changed_at), [0x80000005])
        self.assertIn(" 63 ", self.page.view.text())
        self.assertFalse(self.page.grab().isNull())

    def test_devices_are_never_read(self):
        self.page.go(0x90000000, False)
        self.run_it()
        self.assertFalse([line for line in self.lines if "xp" in line])
        self.assertEqual(self.page.view.data, {})
        self.assertIn("device", self.page.status.text())

    def test_two_pages(self):
        result = []
        memory.read(self.session, 0x80001FF8, 16, False, 0,
                    lambda *a: result.append(a))
        (first, second), error = result[0]
        self.assertEqual((first[0], len(first[1])), (0x80001FF8, 8))
        self.assertEqual(second, (0x80002000, None, memory.NOT_MAPPED))
        self.assertIsNone(error)
        memory.read(self.session, 0xFFFFFFFC, 64, False, 0,
                    lambda *a: result.append(a))
        self.assertEqual(len(result[1][0]), 1)

    def test_late_answers_are_dropped(self):
        self.held = []
        self.run_it()
        asked = len(self.lines)
        self.page.ask()                         # Still waiting
        self.assertEqual(len(self.lines), asked)
        held, self.held = self.held, None
        self.page.go(0x80001000, False)
        for reply, line in held:
            reply(self.answer(line), None)
        self.assertNotIn(0x80000000, self.page.view.data)
        self.page.ask()
        self.assertIn(0x80001000, self.page.view.data)

    def test_watches_are_kept(self):
        self.page.watches.append({"name": "Speed", "address": 0x80000004,
                                  "physical": False, "type": "16 bits"})
        self.page.save_watches()
        self.run_it()
        self.assertEqual(self.page.table.item(0, 1).text(), "1284  (0x0504)")
        saved = machines.Library().machines[0].watches
        self.assertEqual(saved[0]["name"], "Speed")
        self.session.qmp_ready = False
        self.session.set_state(session.OFF)
        self.assertEqual(self.page.table.item(0, 1).text(), "")
        self.assertEqual(self.page.view.data, {})
        self.page.table.setCurrentCell(0, 0)
        self.page.remove_watch()
        self.assertEqual(machines.Library().machines[0].watches, [])

    def test_a_build_without_the_commands(self):
        self.session.execute = lambda command, reply=None, **_: reply(
            None, "The command human-monitor-command has not been found")
        self.run_it()
        self.assertFalse(self.page.timer.isActive())
        self.assertIn("cannot", self.page.status.text())

    def test_moving_around(self):
        view = self.page.view
        columns = view.columns
        QTest.keyClick(view, Qt.Key.Key_Up)
        self.assertEqual(view.top, 0x80000000 - columns)
        self.page.go(0xFFFFFFFF, False)
        self.assertLessEqual(view.top + view.size_shown, 1 << 32)
        self.page.address.setText("nonsense")
        self.page.enter_address()
        self.assertEqual(view.cursor, 0xFFFFFFFF)
        self.page.space.setCurrentIndex(1)
        self.assertEqual(view.limit, 1 << 40)


class WindowsTests(Folder):
    """A small kernel: NK.EXE with nk.exe and k.dll, and a.exe with b.dll"""
    KERNEL, PROGRAM = 0x80001000, 0x80003000
    LIBRARY, DRIVER = 0x80005000, 0x80005100
    TABLE = 0x80006000

    def setUp(self):
        super().setUp()
        self.app = QApplication.instance() or QApplication([])
        self.session = session.Session(machines.Library(), machines.Machine(
            "x", "X", "volvo-spa-ihu", {}))
        self.session.execute = self.execute
        self.ram = bytearray(0x10000)               # at 80000000
        self.data = bytearray(0x1000)               # at fffff000
        self.core_1 = bytearray(0x1000)             # at fffd9000
        self.asked = 0
        texts = 0x80008000

        def text(name):
            nonlocal texts
            raw = name.encode("utf-16-le") + b"\0\0"
            start = texts & 0xffff
            self.ram[start:start + len(raw)] = raw
            texts += 0x40
            return start | 0x80000000

        put = self.put
        put(0x80000040, 0x43454345, 0x80000800)
        put(0x80000800 + 84, 7, 0, 0, 0, 0x80000a00, 0x80000a40, 0, 0)
        self.ram[0xa00:0xa07] = b"nk.exe\0"
        put(0x80000a40, 1, 0, 0x80000000, 0, 0, 0x6000)
        for address, following, number, name, base, size in (
                (self.KERNEL, self.PROGRAM, 1, "NK.EXE", 0x80000000,
                 0x80000000),
                (self.PROGRAM, self.KERNEL, 2, "a.exe", 0x10000, 0x8000)):
            put(address, following, 0, 0, number)
            put(address + ce.NAME, text(name))
            put(address + ce.TABLE, self.TABLE)
            put(address + ce.BASE, base, size)
        for address, name, base in ((self.LIBRARY, "b.dll", 0x40010000),
                                    (self.DRIVER, "k.dll", 0x80004000)):
            put(address + 8, address)
            put(address + ce.MODULE_BASE, base)
            put(address + ce.MODULE_SIZE, 0x1000)
            put(address + ce.MODULE_NAME, text(name))
        # The kernel has both in its list. The program has its own entry
        head = self.KERNEL + ce.MODULES
        put(head, self.LIBRARY, self.DRIVER)
        put(self.LIBRARY, self.DRIVER, head)
        put(self.DRIVER, head, self.LIBRARY)
        head, entry = self.PROGRAM + ce.MODULES, 0x80005200
        put(head, entry, entry)
        put(entry, head, head, self.LIBRARY)
        # a.exe has 1 page at 10000, and another in 40100000
        put(self.TABLE, 0x40006c01)
        put(self.TABLE + 0x401 * 4, 0x40000002)
        put(0x80006c00 + 0x10 * 4, 0x4000a002)
        self.ram[0xa000:0xa004] = b"CODE"
        put(ce.PROCESSES, self.KERNEL)
        # The second core has started as the first of the others
        put(ce.KERNEL_DATA + ce.CORE_NUMBER, 0, 0, self.PROGRAM,
            self.KERNEL)
        put(ce.OTHER_CORES + ce.CORE_NUMBER, 1, 0, self.PROGRAM,
            self.PROGRAM)
        self.windows = ce.Windows(self.session)

    def part(self, address):
        for start, data in ((0x80000000, self.ram), (0xffffc000, self.data),
                            (0xfffd9000, self.core_1)):
            if start <= address < start + len(data):
                return data, address - start
        return None, 0

    def put(self, address, *values):
        data, offset = self.part(address)
        struct.pack_into(f"<{len(values)}I", data, offset, *values)

    def execute(self, command, reply=None, **arguments):
        if command != "human-monitor-command":
            reply([{}, {}], None)
            return
        self.asked += 1
        name, *rest = arguments["command-line"].split()
        places = {0x80000000: 0x40000000, 0xffffc000: 0x50000000,
                  0xfffd9000: 0x60000000}
        if name == "info":
            reply("R14=40010004 R15=80004010 PSR=600001d3", None)
            return
        address = int(rest[-1], 16)
        if name == "gva2gpa":
            for start, place in places.items():
                if self.part(address)[0] is self.part(start)[0] and \
                        self.part(address)[0]:
                    reply(f"gpa: {address - start + place:#x}", None)
                    return
            reply("Unmapped", None)
        elif name == "gpa2hva":
            reply("Host virtual address for", None)
        else:
            start = next(v for v, p in places.items() if p == address
                         & 0xf0000000)
            data, offset = self.part(start)
            offset += address & 0xffffff
            count, size = int(rest[0][1:-2]), 4 if rest[0][-1] == "w" else 1
            values = struct.unpack_from(f"<{count}{'I' if size == 4 else 'B'}",
                                        data, offset)
            reply("0: " + " ".join(f"{v:#0{size * 2 + 2}x}"
                                   for v in values), None)

    def refresh(self):
        result = []
        self.windows.refresh(2, result.append)
        return result[0]

    def test_programs_and_modules(self):
        self.assertIsNone(self.refresh())
        kernel, program = self.windows.processes
        self.assertEqual([m.name for m in kernel.modules],
                         ["nk.exe", "k.dll"])
        self.assertEqual((program.name, program.id), ("a.exe", 2))
        self.assertEqual([m.name for m in program.modules], ["b.dll"])
        # A core in the kernel still sees the memory of the last program
        self.assertEqual(self.windows.cores, [(program, kernel),
                                              (program, program)])
        for address, text in (
                (0x80004010, "k.dll + 10"), (0x80000010, "nk.exe + 10"),
                (0x40010004, "b.dll + 4"), (0x10abc, "a.exe + ABC"),
                (0x50000000, "")):
            self.assertEqual(self.windows.describe(address, program), text)
        for text, address in (("B.dll+0x10", 0x40010010), ("k", 0x80004000),
                              ("a.exe + 4", 0x10004), ("c.dll", None),
                              ("b.dll+", None)):
            self.assertEqual(self.windows.parse(text, program), address)

    def test_what_is_known_is_not_read_again(self):
        self.refresh()
        first, self.asked = self.asked, 0
        self.refresh()
        self.assertLess(self.asked, first)
        self.put(self.PROGRAM + ce.MODULES, *[self.PROGRAM + ce.MODULES] * 2)
        self.refresh()
        self.assertEqual(self.windows.processes[1].modules, [])

    def test_no_windows_yet(self):
        self.put(ce.PROCESSES, 0)
        self.assertIn("not started", self.refresh())
        self.assertFalse(self.windows.busy)
        # A list that never ends
        self.put(ce.PROCESSES, self.KERNEL)
        self.put(self.PROGRAM, self.PROGRAM)
        self.assertIsNotNone(self.refresh())

    def test_memory_of_a_program(self):
        self.refresh()
        table = self.windows.named("a.exe").table
        self.assertEqual(table, 0x40006000)
        result = []
        for address in (0x10000, 0x11000, 0x4010a000, 0x80006000):
            memory.read(self.session, address, 4, False, 0,
                        lambda pieces, _: result.append(pieces[0][1]), table)
        self.assertEqual(result, [b"CODE", None, b"CODE",
                                  struct.pack("<I", 0x40006c01)])

    def test_page(self):
        page = debugger.DebuggerWindow()
        self.addCleanup(page.deleteLater)
        page.show()
        page.show_session(self.session)
        self.session.qmp_ready = True
        self.session.set_state(session.RUNNING)
        page.windows.processes = [ce.Process(0, 1, "early.exe", 0, 0, None)]
        page.windows.busy = True
        page.ask_programs()
        self.assertEqual(page.space.itemText(2), "early.exe")
        page.windows.busy = False
        page.ask_programs()
        page.ask()
        self.assertEqual(page.where.text(),
                         "NK.EXE\nPC k.dll + 10  ·  LR b.dll + 4")
        page.space.choose(False, "a.exe")
        page.address.setText("a.exe")
        page.enter_address()
        page.ask()
        self.assertEqual(page.view.data[0x10000], ord("C"))
        self.assertEqual(page.status.text(), "a.exe  ·  a.exe + 0")
        page.programs.set_processes(page.windows.processes)
        page.programs.filter.setText("b.dll")
        tree = page.programs.tree
        self.assertEqual([tree.topLevelItem(i).isHidden() for i in (0, 1)],
                         [True, False])
        page.programs.activate(tree.topLevelItem(1).child(0))
        self.assertEqual((page.view.cursor, page.space.process),
                         (0x40010000, "a.exe"))
        # A watch keeps its program, also when that has ended
        page.watches.append({"name": "", "address": 0x10000,
                             "physical": False, "type": "32 bits",
                             "process": "a.exe"})
        page.save_watches()
        page.ask()
        self.assertIn("45444F43", page.table.item(0, 1).text())
        self.put(self.PROGRAM + ce.NAME, 0x80000a80)
        page.ask_programs()
        page.ask()
        self.assertEqual(page.table.item(0, 1).text(), debugger.NOT_RUNNING)
        self.session.qmp_ready = False
        self.session.set_state(session.OFF)
        self.assertIsNone(page.windows)


class ArmTests(unittest.TestCase):
    def test_text(self):
        for word, expected in (
                (0xe92d40f0, ("push", "{r4-r7, lr}")),
                (0xe24dd00c, ("sub", "sp, sp, #0xc")),
                (0xe5943004, ("ldr", "r3, [r4, #4]")),
                (0xe12fff1e, ("bx", "lr")),
                (0xeb000002, ("bl", "0x1010"))):
            self.assertEqual(arm.text(word, 0x1000), expected)
        self.assertEqual(arm.branch_target(0xeb000002, 0x1000), 0x1010)
        self.assertTrue(arm.is_call(0xeb000002))
        self.assertFalse(arm.is_call(0xea000002))

    def unwind(self, code, at, stack):
        """The registers of the caller, of a function at 1000 with its stack at
        2000"""
        space = {0x1000 + i * 4: w for i, w in enumerate(code)}
        space.update({0x2000 + i * 4: w for i, w in enumerate(stack)})
        regs = [0] * 13 + [0x2000, 0x9999, 0x1000 + at * 4]
        work, answer = arm.unwind(0x1000, 2, regs), None
        while True:
            try:
                address, size = work.send(answer)
            except StopIteration:
                return regs
            answer = b"".join(struct.pack("<I", space.get(address + i, 0))
                              for i in range(0, size, 4))

    def test_unwind(self):
        code = [0xe92d4010, 0xe24dd008,         # push {r4, lr}; sub sp, sp, #8
                0xe3a00000, 0xe28dd008, 0xe8bd8010]
        for at, stack in ((0, []), (1, [4, 0x5000]), (2, [0, 0, 4, 0x5000]),
                          (3, [0, 0, 4, 0x5000]), (4, [4, 0x5000])):
            regs = self.unwind(code, at, stack)
            self.assertEqual(regs[arm.PC], 0x5000 if at else 0x9999)
            self.assertEqual(regs[arm.SP], 0x2000 + len(stack) * 4)
            self.assertEqual(regs[4], 4 if at else 0)


class SymbolTests(Folder):
    def test_files_with_names(self):
        path = self.folder / "names"
        for text, expected in (
                (" Preferred load address is 10000000\r\n"
                 " 0001:00000010  ?Run@App@@QAAXXZ  10001010 f  app.obj\r\n",
                 {0x1010: "?Run@App@@QAAXXZ"}),
                ('"Name","Location","Namespace"\n"Run","40001010","App"\n'
                 '"FUN_40001020","40001020","Global"\n', {0x1010: "App::Run"}),
                ("0x40001010 Run\n40001020 T Stop\n",
                 {0x1010: "Run", 0x1020: "Stop"})):
            path.write_text(text, newline="")
            self.assertEqual(symbols.read_file(path, 0x40000000), expected)
        path.write_text("nothing")
        with self.assertRaises(ValueError):
            symbols.read_file(path, 0)

    def test_nearest(self):
        module = SimpleNamespace(name="b.dll", base=0x40010000)
        table = symbols.Table(module, None)
        table.count, table.pages = 2, {0: [symbols.Function(0x10, 0x20, 1),
                                           symbols.Function(0x30, 0x10, 1)]}
        table.names = {0x10: "Open"}
        table.index()
        for offset, expected in ((0x10, ("Open", 0)), (0x2c, ("Open", 0x1c)),
                                 (0x34, ("sub_40010030", 4)), (0x50, None)):
            self.assertEqual(table.nearest(offset), expected)


class ExecutionTests(WindowsTests):
    """Uses its small kernel. a.exe is on core 1"""
    def setUp(self):
        super().setUp()
        self.properties, self.commands, self.hits = {}, [], ""
        self.registers = {}
        self.session.qmp_ready = True
        self.session.state = session.RUNNING
        self.debugger = self.session.debugger
        self.debugger.cores = 2
        self.places = []
        self.console = commands.Commands(
            self.debugger, lambda *place: self.places.append(place))
        # b.dll has one function at 100: push {r4, lr}; mov r0, #0; pop
        self.library = bytearray(0x1000)
        struct.pack_into("<3I", self.library, 0x100, 0xe92d4010, 0xe3a00000,
                         0xe8bd8010)

    def execute(self, command, reply=None, **arguments):
        reply = reply or (lambda *_: None)
        if command == "qom-set":
            self.properties[arguments["property"]] = arguments["value"]
            reply({}, None)
        elif command == "qom-get":
            reply(self.hits, None)
        elif command in ("stop", "cont"):
            self.commands.append(command)
            reply({}, None)
        elif self.registers and \
                arguments.get("command-line", "").startswith("info reg"):
            reply(" ".join(f"{n}={v:08x}"
                           for n, v in self.registers.items()), None)
        else:
            super().execute(command, reply, **arguments)

    def part(self, address):
        if 0x40010000 <= address < 0x40011000 and hasattr(self, "library"):
            return self.library, address - 0x40010000
        return super().part(address)

    def do(self, line):
        before = len(self.session.log)
        self.console.do(line)
        for _ in range(20):
            QTest.qWait(1)
        return list(self.session.log)[before:]

    def test_hits(self):
        self.assertEqual(execution.parse_hits(
            "break 1 2 40010100\nwatch 0 3 1000 2000 w\nstep 2 30"), [
                execution.Hit("break", 1, 0x40010100, 2),
                execution.Hit("watch", 0, 0x1000, 3, 0x2000, "w"),
                execution.Hit("step", 2, 0x30)])

    def value(self, text):
        found = []
        context = execution.Context(0, [5, 0x10000] + [0] * 14, 0)
        self.debugger.run(self.debugger.evaluate(text, context), found.append)
        return found[0]

    def test_values(self):
        for text, expected in (
                ("r0 == 5 && r1 != 0", 1), ("10 + 2 * 3", 0x16),
                ("(1 + 2) << 4", 0x30), ("-1", 0xffffffff), ("0n10", 10),
                ("!r0 || pc", 0)):
            self.assertEqual(self.value(text), expected)
        for text in ("1 +", "(1", "r0 r1", "1 ; 2"):
            self.assertIsInstance(self.value(text), execution.Problem)

    def test_places(self):
        self.refresh()
        self.debugger.windows = self.windows
        add = self.debugger.add
        table = self.windows.processes[1].table
        for entry, expected in (
                (add(module="b.dll", offset=0x100), [(0x40010100, 0)]),
                (add(module="A.EXE", offset=0x10), [(0x10010, table)]),
                (add(module="late.dll", offset=0), [])):
            self.assertEqual(self.debugger.resolve(entry), expected)
        with self.assertRaises(execution.Problem):
            add(0x40010101)
        number = self.debugger.breakpoints[0]["number"]
        self.assertIn(f"{number} x 40010100 1 0",
                      self.properties["breakpoints"].splitlines())
        self.debugger.remove(*list(self.debugger.breakpoints))
        self.assertEqual(self.properties["breakpoints"], "")

    def stop_at(self, pc, hits):
        self.registers = {"R13": 0x40010800, "R14": 0x40010104, "R15": pc,
                          "PSR": 0x10}
        self.hits = hits
        self.session.state = session.PAUSED
        self.assertTrue(self.debugger.machine_stopped())
        for _ in range(100):
            if self.debugger.paused:
                break
            QTest.qWait(5)

    def test_stop_and_go_on(self):
        self.do("b b.dll+100")
        number = self.debugger.breakpoints[0]["number"]
        self.stop_at(0x40010100, f"break 1 {number} 40010100")
        self.assertTrue(self.debugger.paused)
        self.assertEqual(self.debugger.context.core, 1)
        text = "\n".join(self.session.log)
        self.assertIn(f"[Debugger] Breakpoint {number} at", text)
        self.assertIn("  #0   40010100", text)
        # The core first leaves the breakpoint
        self.do("g")
        self.assertEqual(self.properties["step"], 0)
        self.assertNotIn("cont", self.commands)

    def test_condition_that_is_not_met(self):
        self.do("b b.dll+100 if r0 == 1")
        number = self.debugger.breakpoints[0]["number"]
        self.stop_at(0x40010100, f"break 1 {number} 40010100")
        self.assertFalse(self.debugger.paused)
        self.assertNotIn("Breakpoint", "\n".join(
            l for l in self.session.log if l.startswith("[Debugger]")))

    def test_commands(self):
        self.assertIn("no command", self.do("nonsense")[-1])
        self.assertTrue(any("bt, k" in line for line in self.do("help")))
        self.assertIn("00000016", self.do("? 10 + 6")[-1])
        self.assertIn("paused", self.do("s")[-1])
        self.do("w 80000100 4 w")
        entry = self.debugger.breakpoints[-1]
        self.assertEqual((entry["kind"], entry["module"], entry["offset"],
                          entry["size"]), ("w", "nk.exe", 0x100, 4))
        self.do("bd all")
        self.assertFalse(entry["on"])
        self.do("bc all")
        self.assertEqual(self.debugger.breakpoints, [])

    def test_breakpoint_just_after_going_on(self):
        """The first answers are out of date when it is resumed meanwhile"""
        run, tries = self.debugger.run, []

        def first_is_lost(*rest):
            tries.append(rest)
            rest[4]() if len(tries) == 1 else run(*rest)

        with mock.patch.object(self.debugger, "run", first_is_lost):
            self.do("b b.dll+100")
            QTest.qWait(40)
        self.assertEqual(len(self.debugger.breakpoints), 1)

    def test_dialog_gives_the_same_as_the_console(self):
        dialog = debugger.BreakpointDialog(None, ["a.exe"], "b.dll+100")
        dialog.program.setCurrentText("a.exe")
        dialog.condition.setText("r0 == 5")
        dialog.go_on.setChecked(True)
        self.assertEqual(dialog.command(),
                         "b b.dll+100 in a.exe if r0 == 5 log")
        self.do(dialog.command())
        entry = self.debugger.breakpoints[0]
        self.assertEqual((entry["process"], entry["condition"],
                          entry["go_on"]), ("a.exe", "r0 == 5", True))
        again = debugger.BreakpointDialog(None, [], entry=entry)
        self.assertEqual((again.process, again.condition.text()),
                         ("a.exe", "r0 == 5"))

    def test_console(self):
        console = log.Console()
        console.show_session(self.session)
        QTest.keyClicks(console.line, "? 1")
        QTest.keyClick(console.line, Qt.Key.Key_Return)
        self.assertIn("> ? 1", console.view.toPlainText())
        QTest.keyClick(console.line, Qt.Key.Key_Up)
        self.assertEqual(console.line.text(), "? 1")
        # It follows new lines, unless the user has scrolled up
        console.resize(300, 200)
        console.show()
        bar = console.view.verticalScrollBar()

        def add():
            console.add("\n".join(["short"] * 30 + ["long" * 100]))
            console.flush()
            QTest.qWait(5)

        add()
        add()
        self.assertGreater(bar.maximum(), 0)
        self.assertEqual(bar.value(), bar.maximum())
        bar.setValue(3)
        add()
        self.assertEqual(bar.value(), 3)
        console.forget(self.session)
        self.assertEqual(console.commands, {})


class DriverDisplayTests(Folder):
    SOUND = bytes.fromhex("0305") + b"".join(
        bytes([i, kind, 0, 1, 0]) + struct.pack(">I", len(data)) + data
        for i, kind, data in ((1, 1, b"FM\xc3\xa9 radio\0"), (2, 1, b""),
                              (3, 0, b"picture"), (4, 1, b"---\0"),
                              (5, 1, b"87.0  MHz\0")))

    def test_texts(self):
        self.assertEqual(dim.texts(self.SOUND, 2), ["FM\u00e9 radio",
                                                    "87.0 MHz"])
        for end in range(len(self.SOUND)):      # Any part is fine
            dim.texts(self.SOUND[:end], 2)
        self.assertEqual(dim.texts(b"\0\0\4" + b"\1\1\0\1\0\0\0\0\3A\nB",
                                   3), ["A B"])

    def test_window(self):
        self.app = QApplication.instance() or QApplication([])
        s = session.Session(machines.Library(), machines.Machine(
            "x", "X", "volvo-spa-ihu", {}))
        asked = []

        def execute(command, reply=None, **arguments):
            if arguments.get("path") == "/machine/dim":
                asked.append(arguments["property"])
                reply(self.SOUND.hex() if arguments["property"] == "sound"
                      else "", None)
        s.execute = execute
        s.send = lambda *_: None
        parent = QWidget()
        window = dim.DriverDisplay(parent)
        self.addCleanup(parent.deleteLater)
        window.show_session(s)
        index = window.number(s)
        self.assertEqual(index, len(s.board["screens"]) - 1)

        s.set_state(session.RUNNING)
        s.screens = [s.make_screen(i) for i in range(index + 1)]
        self.assertEqual([r.watched for r in s.screens], [True, False])
        self.assertFalse(window.timer.isActive())
        window.show()
        self.assertTrue(s.screens[index].watched)
        self.assertTrue(s.make_screen(index).watched)   # after a new start
        window.ask()
        self.assertEqual(asked, ["sound", "navigation"])
        self.assertEqual(window.lines["Media"].text(), "FM\u00e9 radio \u00b7 "
                                                       "87.0 MHz")
        screen = s.screens[index]
        screen.resize(640, 480)
        screen.ready = True
        s.screen_updated.emit(index)
        self.assertTrue(window.picture.image.isNull())      # All black
        screen.pixels[0] = 1
        s.screen_updated.emit(index)
        self.assertEqual(window.picture.image.width(), 640)
        self.assertFalse(window.grab().isNull())

        s.set_state(session.OFF)
        self.assertTrue(window.picture.image.isNull())
        self.assertEqual(window.lines["Media"].text(), "")
        window.close()
        self.assertFalse(screen.watched)
        self.assertFalse(window.timer.isActive())
        window.show()
        window.show_session(None)
        self.assertFalse(screen.watched)


class CaptureTests(Folder):
    """Recording internet traffic"""

    def test_record(self):
        self.app = QApplication.instance() or QApplication([])
        s = session.Session(machines.Library(), machines.Machine(
            "x", "X", "volvo-spa-ihu", {}))
        self.assertFalse(s.internet)
        s.machine.options["internet"] = "on"
        self.assertTrue(s.internet)
        sent, notes = [], []
        s.note.connect(notes.append)
        s.execute = lambda command, reply=None, **a: sent.append(
            (command, a, reply))
        s.control = lambda id, path: s.replies.pop(id)(
            {"id": id, "path": "there " + path})
        first, second = (str(self.folder / n) for n in ("a.pcap", "b.pcap"))
        s.record(first)                     # waits for the start
        self.assertEqual(sent, [])
        s.connected({"running": True}, None)
        command, arguments, reply = next(
            e for e in sent if e[0] == "object-add")
        self.assertEqual((arguments["netdev"], arguments["file"]),
                         ("net", "there " + first))
        s.record("")
        self.assertEqual(sent[-1][:2],
                         ("object-del", {"id": arguments["id"]}))
        self.assertIn("Saved a.pcap", notes)
        s.record(second)
        sent[-1][2](None, "no such folder")
        self.assertEqual(s.capture, "")
        self.assertIn("no such folder", notes[-1])
        s.record(str(self.folder / "missing" / "c.pcap"))
        self.assertEqual(s.capture, "")
        s.awake.stop()
        s.listener.stop()
        s.full_start.stop()


class SubCpuTests(Folder):
    TEXT = "1500 < b801 \n2000 > a985 0de0\n2100 ! ad96 01\n2200 < 9504 03ff\n"

    def setUp(self):
        super().setUp()
        self.app = QApplication.instance() or QApplication([])
        self.session = session.Session(machines.Library(), machines.Machine(
            "x", "X", "volvo-spa-ihu", {}))
        self.answer, self.sent, self.refuse = (self.TEXT, None), [], None
        self.session.execute = self.execute
        self.page = subcpu.SubCpuPage()
        self.addCleanup(self.page.deleteLater)
        self.page.show_session(self.session)
        self.session.qmp_ready = True
        self.session.set_state(session.RUNNING)

    def execute(self, command, reply=None, **arguments):
        if command == "qom-get":
            reply(*self.answer)
        elif command == "qom-set":
            self.sent.append(arguments["value"])
            reply({}, self.refuse)

    def shown(self):
        model = self.page.model
        return [[model.index(row, column).data() for column in range(4)]
                for row in range(model.rowCount())]

    def test_shows_and_filters(self):
        self.session.listen()
        self.assertEqual(self.shown(), [
            ["2.00", "→", "a9 85", "Speed: 50 km/h"],
            ["2.10", "✕", "ad 96", "Night: yes"],
            ["2.20", "←", "95 04", "Play a tap sound: 3"]])
        self.assertEqual(len(self.session.traffic), 4)
        self.page.filter.setText("speed")
        self.page.rebuild()
        self.assertEqual(len(self.shown()), 1)
        self.page.filter.setText("")
        self.page.rebuild()
        self.assertEqual(len(self.shown()), 4)
        self.session.listen()
        self.assertEqual(len(self.shown()), 8)
        self.assertFalse(self.page.grab().isNull())
        self.page.clear()
        self.assertEqual((self.shown(), len(self.session.traffic)), ([], 0))

    def test_follows_the_newest(self):
        self.page.resize(340, 400)
        self.page.show()
        bar = self.page.table.verticalScrollBar()
        for _ in range(20):
            self.session.listen()
            self.app.processEvents()
        self.assertGreater(bar.maximum(), 0)
        self.assertEqual(bar.value(), bar.maximum())
        self.page.status.setText("Two\nlines")          # makes it smaller
        self.app.processEvents()
        self.session.listen()
        self.app.processEvents()
        self.assertEqual(bar.value(), bar.maximum())
        bar.setValue(5)
        self.session.listen()
        self.app.processEvents()
        self.assertEqual(bar.value(), 5)

    def test_an_old_build(self):
        self.answer = None, "Property '.traffic' not found"
        self.session.listen()
        self.assertTrue(self.session.traffic_missing)
        self.assertIn("cannot", self.page.status.text())
        self.assertFalse(self.page.replay_button.isEnabled())

    def test_sends(self):
        for text, fits in (("a9 85 0d e0", True), ("A9850DE0", True),
                           ("0xa9 0x85", True), ("a9", False), ("a98", False),
                           ("a985" + "00" * 32, True),
                           ("a985" + "00" * 33, False), ("hello", False)):
            self.page.input.setText(text)
            self.assertEqual(self.page.send_button.isEnabled(), fits, text)
        self.page.input.setText("a9 85 0d e0")
        self.refuse = "the guest does not take messages now"
        self.page.send()
        self.assertEqual(self.sent, ["a9850de0"])
        self.assertIn("does not take", self.page.status.text())

    def test_file_and_replay(self):
        self.session.listen()
        path = self.folder / "messages.txt"
        with mock.patch.object(subcpu.QFileDialog, "getSaveFileName",
                               return_value=(str(path), "")):
            self.page.save()
        lines = path.read_text("utf-8").splitlines()
        self.assertEqual(lines[1], "2.000 > a985 0de0 # Speed: 50 km/h")
        read = [messages.parse_line(line) for line in lines]
        self.assertEqual(read, list(self.session.traffic))
        path.write_text("# mine\n1.0 > a985 0001 # Speed\n1.1 > ff28 00\n"
                        "1.2 > 8185 01 # Shut down\n1.3 < 9504 01\n11.0 > ad96 01\n",
                        "utf-8")
        with mock.patch.object(subcpu.QFileDialog, "getOpenFileName",
                               return_value=(str(path), "")):
            self.page.toggle_replay()
        # Neither calls nor what switches the IHU off, and with the same gaps
        self.assertEqual(self.sent, ["a9850001"])
        self.session.set_state(session.PAUSED)
        self.page.replay_start -= 20
        self.page.send_due()
        self.assertEqual(len(self.sent), 1)
        self.session.set_state(session.RUNNING)
        self.page.send_due()
        self.assertEqual(self.sent, ["a9850001", "ad9601"])
        self.assertFalse(self.page.replay)
        self.assertIn("Replayed 2", self.page.status.text())

    def test_strange_messages(self):
        for line in ("", "1 < a985 0", "x", "1 ? a985 00", "1 < a98 00"):
            self.assertIsNone(messages.parse_line(line))
        short = messages.parse_line("1 > 8585 01")
        self.assertEqual(messages.summary(short), "Car status  01")
        view = messages.parse_line("1 < 5312 4402")
        self.assertEqual(messages.describe(view),
                         "Wants a camera view: rear, zoomed")
        call = messages.parse_line("1 < ff01 0901240000050001000100ff")
        self.assertEqual(messages.describe(call),
                         "Call 01000001, part 1")



def program(base=0x10000000, machine=0x1c2, value=0x1010, flags=0x2102):
    """A DLL with a section for code, one for data and one for relocation. The
    word at 0x1008 is the address of value, in the DLL"""
    data = bytearray(0x800)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 0x3c, 0x80)
    struct.pack_into("<4sHHIIIHH", data, 0x80, b"PE\0\0", machine, 3, 1, 0,
                     0, 224, flags)
    o = 0x98
    struct.pack_into("<H", data, o, 0x10b)
    struct.pack_into("<I", data, o + 16, 0x1000)
    struct.pack_into("<3I", data, o + 28, base, 0x1000, 0x200)
    struct.pack_into("<2I", data, o + 56, 0x4000, 0x200)
    struct.pack_into("<I", data, o + 92, 16)
    struct.pack_into("<2I", data, o + 96 + 40, 0x3000, 12)
    for i, (size, look) in enumerate(((0x1c, 0x60000020), (8, 0xc0000040),
                                      (12, 0x42000040))):
        struct.pack_into("<8s6I2HI", data, o + 224 + 40 * i, b"s%d" % i, size,
                         0x1000 * (i + 1), 0x200, 0x200 * (i + 1), 0, 0, 0, 0,
                         look)
    struct.pack_into("<I", data, 0x208, base + value)
    data[0x20c:0x214] = b"codecode"
    data[0x400:0x408] = b"variable"
    struct.pack_into("<2I2H", data, 0x600, 0x1000, 12, 0x3008, 0)
    return bytes(data)


def ce_image():
    """The module a.dll at 0x40010000 and the file b.txt"""
    data = bytearray(0x3000)
    a = nk.BASE

    def put(offset, form, *values):
        struct.pack_into(form, data, offset, *values)

    toc = 0x2000
    data[0x40:0x44] = b"ECEC"
    put(0x44, "<2I", a + toc, toc)
    put(toc + 8, "<4I", a, a + 0x2f00, 1, a + 0x100000)
    put(toc + 0x30, "<I", 1)
    put(toc + 0x54, "<8I", 0x807, 0, 0, 99, a + 0x100, a + 0x200, a + 0x300,
        a)
    put(toc + 0x74, "<7I", 0x807, 0, 0, 5, 5, a + 0x110, a + 0x120)
    data[0x100:0x106], data[0x110:0x116] = b"a.dll\0", b"b.txt\0"
    data[0x120:0x125] = b"hello"
    put(0x200, "<HHIIHHIIIII", 1, 0x2102, 0x1000, 0x40010000, 7, 0, 0, 0x2000,
        0, 0, 1)
    put(0x26c, "<H", 9)
    put(0x300, "<6I", 8, 0x1000, 0x1000, a + 0x1000, 0x40011000, 0x60000020)
    data[0x1000:0x1008] = b"old code"
    return bytes(data)


def slots(data, size=0x1800):
    return b"".join(nk.make_slot(data[i:i + size])
                    for i in range(0, len(data), size))


class KernelTests(Folder):
    def built(self, kernel, replacements):
        extents, size = nk.build(kernel, nk.patch(kernel, replacements),
                                 self.folder / "new")
        self.addCleanup(kernel.__exit__)
        self.assertTrue(all(e.offset % 512 == e.bytes % 512 == 0
                            for e in extents))
        result = nk.Nk(images.Image(extents))
        self.addCleanup(result.__exit__)
        # What the bootloader adds up ends with the last block
        with images.Image(extents) as image:
            image.seek(image.size - nk.SLOT + 8)
            stored, = struct.unpack("<I", image.read(4))
            self.assertEqual(size, image.size - nk.SLOT + (stored + 3 & ~3))
        return result, extents

    def test_formats(self):
        raw = ce_image()
        records = b"B000FF\n" + struct.pack("<2I", nk.BASE, len(raw))
        for start in (0, 0x1800):
            piece = raw[start:start + 0x1800]
            records += struct.pack("<3I", nk.BASE + start, len(piece),
                                   sum(piece)) + piece
        records += struct.pack("<3I", 0, nk.BASE + 0x1000, 0)
        # Other data can follow, and a file can end within the last slot
        for data in (raw, records, slots(raw) + b"x" * nk.SLOT,
                     slots(raw)[:nk.SLOT + 0x1900]):
            with nk.Nk.open(self.write("nk.bin", data)) as kernel:
                self.assertEqual([(e.name, e.module) for e in kernel.entries],
                                 [("a.dll", True), ("b.txt", False)])
                self.assertEqual(kernel.extract(kernel.find("B.TXT")),
                                 b"hello")
                result, _ = self.built(kernel, [])
                self.assertEqual(result.read(nk.BASE, 0x2f00), raw[:0x2f00])

    def test_not_an_image(self):
        raw = ce_image()
        for data in (b"", bytes(5000), slots(raw)[:nk.SLOT], raw[:0x2100],
                     b"B000FF\n" + bytes(80)):
            with self.assertRaises(nk.NkError):
                nk.Nk.open(self.write("nk.bin", data))

    def test_replacing(self):
        path = self.write("nk.bin", slots(ce_image()))
        with nk.Nk.open(path) as kernel:
            text = os.urandom(5_000_00)
            result, extents = self.built(kernel, [
                (kernel.find("b.txt"), text),
                (kernel.find("a.dll"), program())])
        # The first slot is still that of the dump
        self.assertEqual((extents[0].path, extents[0].offset), (path, 0))
        self.assertEqual(result.extract(result.find("b.txt")), text)
        entry = result.find("a.dll")
        code, data = result.section_list(entry)
        self.assertEqual((code.address, code.stored, code.data % 0x1000),
                         (0x40011000, 0x1000, 0))
        self.assertEqual(result.read(code.data + 8, 12),
                         struct.pack("<I", 0x40011010) + b"codecode")
        self.assertEqual(result.read(data.data, 8), b"variable")
        # One that comes from the image can go back into it
        again = nk.check(result, entry, result.extract(entry))
        self.assertEqual([s.rva for s, _ in again.sections], [0x1000, 0x2000])

    def test_unsuitable_programs(self):
        with nk.Nk.open(self.write("nk.bin", ce_image())) as kernel:
            entry = kernel.find("a.dll")
            fixed = bytearray(program())
            struct.pack_into("<2I", fixed, 0x98 + 96 + 40, 0, 0)
            for data, reason in ((b"text", "Not a program"),
                                 (program(machine=0x14c), "Not for ARM"),
                                 (program(flags=0x102), "cannot replace"),
                                 (bytes(fixed), "/FIXED"),
                                 (program()[:0x500], "incomplete"),
                                 (program()[:0x90], "incomplete")):
                with self.assertRaisesRegex(nk.NkError, reason):
                    nk.check(kernel, entry, data)
            with self.assertRaisesRegex(nk.NkError, "too big"):
                nk.patch(kernel, [(kernel.find("b.txt"), bytes(0x100000))])

    def test_addresses_in_instructions(self):
        # movw r0, #0x1234; movt r0, #0x1000, for ARM and Thumb
        arm = bytearray(struct.pack("<2I", 0xe3010234, 0xe3410000))
        nk.move_wide_arm(arm, 0, 0x3000f000)
        self.assertEqual(arm, struct.pack("<2I", 0xe3000234, 0xe3440001))
        thumb = bytearray(struct.pack("<4H", 0xf241, 0x2034, 0xf2c1, 0x0000))
        nk.move_wide_thumb(thumb, 0, 0x3000f800)
        self.assertEqual(thumb, struct.pack("<4H", 0xf640, 0x2034, 0xf2c4,
                                            0x0001))

    def test_compressed_pages(self):
        # A block of LZX that is not compressed, a page that is not, zeros
        bits = 3 << 28 | 8 << 4         # no translation, type 3, 8 bytes
        block = struct.pack("<2H3I", bits >> 16, bits & 0xffff, 1, 1, 1)
        self.assertEqual(lzx.unpack(block + b"12345678", 8), b"12345678")
        page = os.urandom(0x1000)
        size, ends = 0x2005, (0x100c, 0x100c, 0x1011)
        data = b"".join(n.to_bytes(3, "little") for n in (size, *ends))
        self.assertEqual(nk.unpack_pages(data + page + b"12345"),
                         page + bytes(0x1000) + b"12345")
        with self.assertRaises(nk.NkError):
            nk.unpack_pages(data + page)


class PatchedStartTests(Folder):
    def setUp(self):
        super().setUp()
        start = 100
        flash = bytearray(os.urandom(images.QSPI_SIZE))
        emmc = bytearray(start * 512) + slots(ce_image()) + bytes(8 * nk.SLOT)
        emmc[446:512] = bytes(64) + b"\x55\xaa"
        for offset in machines.match_qspi.RECORDS:
            record = bytearray(0xf4)
            size = nk.SLOT + 0x1815 if offset == 0xf0000 else 64
            struct.pack_into("<5I", record, 0, 0x1000, size, 0, 0, start)
            struct.pack_into("<I", record, 0xf0,
                             machines.match_qspi.record_sum(record))
            flash[offset:offset + 0xf4] = machines.match_qspi.swap(record)
        self.library = machines.Library()
        self.machine = machines.Machine("x", "X", "volvo-spa-ihu", {
            "qspi": {"path": self.write("qspi", flash)},
            "emmc": {"path": self.write("emmc", emmc)}})
        self.new = self.write("b.txt", b"new text")
        self.machine.patches = [{"name": "b.txt", "module": False,
                                 "path": self.new, "on": True}]
        kinds = {"qspi": "qspi", "emmc": "emmc"}
        patch = mock.patch.object(images, "identify", lambda path: images.Info(
            kinds.get(Path(path).name, ""), 0))
        patch.start()
        self.addCleanup(patch.stop)

    def test_request(self):
        stock = machines.prepare(self.library, self.machine)
        request = machines.prepare(self.library, self.machine, True)
        self.assertEqual((stock["read_only"], request["read_only"]),
                         (False, True))
        self.assertEqual(request["patched"], [f"b.txt: {self.new}"])
        for old, new in zip(stock["drives"], request["drives"]):
            # What was saved belongs to the disks without the patches
            self.assertEqual(new["original"], {k: v for k, v in old.items()
                                               if k in new["original"]})
        extents = [images.Extent(**e) for e in request["drives"][1]["extents"]]
        with images.Image(extents) as emmc, \
                open(request["drives"][0]["path"], "rb") as flash:
            self.assertEqual(emmc.size, os.path.getsize(
                self.machine.file("emmc")))
            with nk.Nk(emmc, 100 * 512) as kernel:
                self.assertEqual(kernel.extract(kernel.find("b.txt")),
                                 b"new text")
            flash.seek(0xf0000)
            record = machines.match_qspi.swap(flash.read(20))
            _, size, total = struct.unpack_from("<3I", record)
            emmc.seek(100 * 512)
            self.assertEqual(total, machines.match_qspi.checksum(
                emmc.read(size)))

    def test_missing_file(self):
        os.remove(self.new)
        with self.assertRaisesRegex(machines.SetupError, "b.txt"):
            machines.prepare(self.library, self.machine, True)

    def test_application_partition_selection(self):
        path = Path(self.machine.file("qspi"))
        flash = bytearray(path.read_bytes())
        flash[0x1e0000:0x1f0000] = b"\xff" * 0x10000
        flash[0x1f0000:0x200000] = boot_area(1)
        path.write_bytes(flash)
        self.machine.options["application_partition"] = "3"
        for patched in (False, True):
            with self.subTest(patched=patched):
                qspi = machines.prepare(
                    self.library, self.machine, patched)["drives"][0]
                paired = Path(qspi["path"]).read_bytes()
                self.assertEqual(paired[0x1f0000:0x200000], boot_area(2))
        self.assertEqual(path.read_bytes(), flash)

    def test_only_one_start(self):
        s = session.Session(self.library, self.machine)
        with mock.patch.object(session.threading, "Thread"):
            s.start(patched=True)
            self.assertTrue(s.read_only)
            s.begin_full_start()
            self.assertTrue(s.full_start.isActive())
            s.finish("")
            self.assertFalse(s.with_patches or s.read_only)
            s.start()
            s.begin_full_start()
            self.assertFalse(s.full_start.isActive())
            s.finish("")

    def wait(self, dialog):
        for _ in range(500):
            QApplication.processEvents()
            if not dialog.task:
                return
            QTest.qWait(10)
        self.fail("The image was not read")

    def test_dialog(self):
        dialog = patched.PatchedStart(self.library, self.machine, None)
        self.assertFalse(dialog.start_button.isEnabled())
        self.wait(dialog)
        self.assertTrue(dialog.start_button.isEnabled())
        dialog.add([self.write("a.dll", b"nonsense")])
        self.assertEqual(dialog.states, ["Ready", "Not a program file"])
        self.assertFalse(dialog.start_button.isEnabled())
        # The same name replaces the choice, and one that is off does not count
        dialog.add([self.write("other/A.DLL", program())])
        self.assertEqual(dialog.states, ["Ready", "Ready"])
        dialog.table.item(0, patched.NAME).setCheckState(
            Qt.CheckState.Unchecked)
        dialog.table.selectRow(1)
        saved = str(self.folder / "saved.dll")
        with mock.patch.object(patched.QFileDialog, "getSaveFileName",
                               return_value=(saved, "")):
            dialog.save_original()
        self.assertEqual(Path(saved).read_bytes()[:2], b"MZ")
        dialog.forget.setChecked(False)
        dialog.accept()
        self.assertEqual([(p["name"], p["on"]) for p in self.machine.patches],
                         [("b.txt", False), ("a.dll", True)])
        self.assertTrue(self.machine.keep_patched)

    def test_dialog_with_an_own_image(self):
        self.machine.patches = []
        dialog = patched.PatchedStart(self.library, self.machine, None)
        self.wait(dialog)
        self.assertFalse(dialog.start_button.isEnabled())
        own = self.write("own.bin", ce_image())
        self.assertTrue(patched.is_kernel(own))
        dialog.kernel = own
        dialog.load()
        self.wait(dialog)
        self.assertTrue(dialog.start_button.isEnabled())
        dialog.kernel = self.new
        dialog.load()
        self.wait(dialog)
        self.assertIn("not a Windows CE image", dialog.state.text())
        dialog.reject()
        self.assertEqual(self.machine.kernel, self.new)


if __name__ == "__main__":
    unittest.main()
