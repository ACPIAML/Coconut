"""The USB devices of this computer, to plug into an IHU."""
import ctypes
from dataclasses import dataclass
import re

USBDK_PAGE = "https://github.com/daynix/UsbDk/releases"
# Drivers through which QEMU can use a device without UsbDk
OPEN_DRIVERS = {"winusb", "libusbk", "libusb0"}
DISK_DRIVERS = {"usbstor", "uaspstor"}


@dataclass
class Device:
    bus: int
    port: str
    vendor: int
    product: int
    name: str = ""
    driver: str = ""
    usbdk: bool = False         # QEMU gets it through UsbDk
    needs_usbdk: bool = False   # or Windows does not hand it over

    @property
    def title(self):
        return self.name or f"USB device {self.vendor:04x}:{self.product:04x}"

    @property
    def is_disk(self):
        return self.driver.lower() in DISK_DRIVERS


def parse(text):
    """The answer to QEMU's "info usbhost" """
    return [Device(int(bus), port, int(vendor, 16), int(product, 16),
                   name.strip(), usbdk=bool(way))
            for bus, port, way, vendor, product, name in re.findall(
                r"Bus (\d+), Addr \d+, Port ([\d.]+), .* Mb/s(, UsbDk)?\n"
                r".*USB device ([0-9a-f]{4}):([0-9a-f]{4})(?:, (.*))?", text)]


def on_windows(devices):
    """The devices with what Windows knows about them, as QEMU only has numbers
    there. With UsbDk it lists them twice, and this chooses how to use each.
    UsbDk makes a device reconnect, and phones do not take that well"""
    known, usbdk = windows_devices(), any(d.usbdk for d in devices)
    chosen = []
    for device in devices:
        device.name, device.driver = known.get(
            (device.vendor, device.product), ("", ""))
        is_open = device.driver.lower() in OPEN_DRIVERS
        device.needs_usbdk = not usbdk and not is_open
        if device.usbdk == (usbdk and not is_open):
            chosen.append(device)
    return chosen


class Guid(ctypes.Structure):
    _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16),
                ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]


class PropertyKey(ctypes.Structure):
    _fields_ = [("group", Guid), ("number", ctypes.c_uint32)]


def property_key(a, b, c, d, number):
    return PropertyKey(Guid(a, b, c, (ctypes.c_ubyte * 8)(*bytes.fromhex(d))),
                       number)


# What the device calls itself, what its driver calls it, and that driver
REPORTED_NAME = property_key(0x540b947e, 0x8b40, 0x45bc,
                             "a8a26a0b894cbda2", 4)
DESCRIPTION = property_key(0xa45c254e, 0xdf1c, 0x4efd, "802067d146a850e0", 2)
SERVICE = property_key(0xa45c254e, 0xdf1c, 0x4efd, "802067d146a850e0", 6)


def windows_devices():
    """{(vendor, product): (name, driver)} of what is plugged in"""
    manager = ctypes.windll.cfgmgr32
    present = 0x100 | 0x1           # of one enumerator: that of USB
    size = ctypes.c_ulong()
    if manager.CM_Get_Device_ID_List_SizeW(ctypes.byref(size), "USB",
                                           present):
        return {}
    names = ctypes.create_unicode_buffer(size.value)
    if manager.CM_Get_Device_ID_ListW("USB", names, size, present):
        return {}

    def text(node, key):
        kind, length = ctypes.c_ulong(), ctypes.c_ulong(1024)
        value = ctypes.create_unicode_buffer(512)
        failed = manager.CM_Get_DevNode_PropertyW(
            node, ctypes.byref(key), ctypes.byref(kind), value,
            ctypes.byref(length), 0)
        return "" if failed else value.value.strip()

    result = {}
    for name in names[:size.value].split("\0"):
        # The parts of a device with several functions have &MI_ in theirs
        match = re.fullmatch(r"USB\\VID_(\w{4})&PID_(\w{4})\\.+", name, re.I)
        node = ctypes.c_ulong()
        if match and not manager.CM_Locate_DevNodeW(ctypes.byref(node), name,
                                                    0):
            result[int(match[1], 16), int(match[2], 16)] = (
                text(node, REPORTED_NAME) or text(node, DESCRIPTION),
                text(node, SERVICE))
    return result
