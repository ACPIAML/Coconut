"""The messages between the IHU and its sub-CPU, and what they mean."""
from dataclasses import dataclass
import re

FROM_IHU, TO_IHU, REFUSED = "<", ">", "!"
KEEP_ALIVE = "b801"
MESSAGE_BYTES = 34          # the most that QEMU sends to the IHU
GEARS = (("P", 0, "Park"), ("R", 2, "Reverse"), ("N", 3, "Neutral"),
         ("D", 1, "Drive"))
IGNITION = ("Abandoned", "Inactive", "Convenience", "Active", "Driving")
LINE = re.compile(r"\s*(\d+(?:\.\d+)?) ([<>!]) ([0-9a-f]{4}) ?([0-9a-f]*)\s*"
                  r"(?:#.*)?")
CALL_HEADER = 11


@dataclass(frozen=True)
class Message:
    time: float                     # seconds since the IHU was switched on
    direction: str
    code: str                       # command and sub-command, 4 digits
    data: bytes

    @property
    def text(self):
        return self.code + self.data.hex()

    def line(self):
        """As it is in a file"""
        name = describe(self)
        return f"{self.time:.3f} {self.direction} {self.code} " + \
            self.data.hex() + (f" # {name}" if name else "")


def parse_line(text, divide=1):
    found = LINE.fullmatch(text.rstrip())
    if not found or len(found[4]) % 2:
        return None
    return Message(float(found[1]) / divide, found[2], found[3],
                   bytes.fromhex(found[4]))


def parse_message(text):
    """The hexadecimal digits of a message, or None"""
    text = re.sub(r"[\s,]|0x", "", text.lower())
    if re.fullmatch(r"([0-9a-f]{2}){2,%d}" % MESSAGE_BYTES, text):
        return text
    return None


# What is known about messages: a name, and what makes a text of the data

def choice(names):
    return lambda d: names.get(d[0], f"{d[0]}")


def switch(d):
    return "yes" if d[0] else "no"


def date(d):
    return (f"20{d[0]:02}-{d[1]:02}-{d[2]:02} "
            f"{d[3]:02}:{d[4]:02}:{d[5]:02}")


def number(d):
    return str(int.from_bytes(d))


MOTION = choice(dict.fromkeys((1, 2, 3), "standing") |
                dict.fromkeys((4, 5), "forward") |
                dict.fromkeys((6, 7), "backward"))
GEAR = choice({value: name for name, value, _ in GEARS})


def speed(d):
    return f"{int.from_bytes(d[:2]) * 0.00391 * 3.6:.0f} km/h"


def ignition(d):
    return IGNITION[d[4]].lower()


# The last byte. The early display driver sends another one before it
VIEWS = {0: "none", 1: "rear", 2: "rear, zoomed", 7: "from above"}


def view(d):
    return VIEWS.get(d[-1], str(d[-1]))


NAMES = {
    "0181": ("Button", choice({0: "released", 0x5a: "home"})),
    "5302": ("Asks whether the camera is ready", None),
    "5303": ("Asks for the gear", None),
    "5305": ("Asks for the camera view", None),
    "5306": ("Asks for the doors", None),
    "530a": ("Asks for the motion", None),
    "530e": ("Camera guide lines", choice({0: "off", 1: "on"})),
    "5312": ("Wants a camera view", view),
    "5315": ("Takes over the camera", None),
    "5383": ("Gear", GEAR),
    "5384": ("Camera status", None),
    "5385": ("Camera view", view),
    "5386": ("Doors", None),
    "538a": ("Motion, for the camera", MOTION),
    "8103": ("Programs have been told to stop", None),
    "8106": ("Ready to lose its power", None),
    "8185": ("Shut down", None),
    "8504": ("Asks for the car's status", None),
    "8584": ("Car status", ignition),
    "8585": ("Car status", ignition),
    "9118": ("Asks for the volume compensation", None),
    "9504": ("Play a tap sound", lambda d: str(d[0])),
    "960b": ("Asks for the camera and language", None),
    "960f": ("Asks for the equipment and status", None),
    "968a": ("Equipment of the car", None),
    "968b": ("Camera and language", None),
    "968f": ("Car status", ignition),
    "9c01": ("Display power", switch),
    "a208": ("The clock was set", date),
    "a288": ("Set the clock", date),
    "a289": ("GPS time", date),
    "a28b": ("Global time", number),
    "a406": ("Asks for the seat position", None),
    "a985": ("Speed", speed),
    "ad8f": ("Motion", MOTION),
    "ad93": ("Locks", None),
    "ad96": ("Night", switch),
    "ae99": ("Low fuel", switch),
    "ae9a": ("Low fuel warning", switch),
    "af80": ("Fuel used", number),
    "af81": ("Fuel used, filtered", number),
    "af84": ("Distance", number),
    "b503": ("Asks for the driver profile", None),
    "b583": ("Driver profile", number),
    KEEP_ALIVE: ("Still running", None),
}


def describe(message):
    """What it means, or an empty text"""
    data = message.data
    if message.code.startswith("ff") and len(data) >= CALL_HEADER:
        function = data[7:9] + data[10:8:-1]
        return f"Call {function.hex()}, part {data[1]}"
    name, show = NAMES.get(message.code, ("", None))
    if show and data:
        try:
            return f"{name}: {show(data)}"
        except IndexError:
            pass                    # shorter than expected
    return name


def summary(message):
    """What it means. The data are added if they are not explained"""
    name = describe(message)
    if ":" in name or name.startswith("Call "):
        return name
    return "  ".join(filter(None, (name, message.data.hex(" "))))


def matcher(text):
    """A function that says whether a message fits the filter. All words have
    to be in it, and those with a minus must not be"""
    words = text.lower().split()
    wanted = [w for w in words if not w.startswith("-")]
    unwanted = [w[1:] for w in words if w.startswith("-") and w != "-"]

    def fits(message):
        text = f"{message.text} {describe(message).lower()}"
        return all(w in text for w in wanted) and \
            not any(message.text.startswith(w) or w in describe(
                message).lower() for w in unwanted)
    return fits
