"""The part of the VNC (RFB 3.8) protocol needed to show one QEMU screen."""
import struct
import threading
import time

RAW, DESKTOP_SIZE = 0, -223
PIXEL_FORMAT = struct.pack(">BBBBHHHBBB3x", 32, 24, 0, 1, 255, 255, 255,
                           16, 8, 0)    # Same as QImage.Format_RGB32


class Rfb:
    """Give received data to feed(). Pixels are then in `pixels`.

    send(data) is called with what has to go to the server, resized(w, h) after
    a new buffer was made, and updated() after its contents changed. All of them
    are called from the thread that calls feed().
    """

    def __init__(self, send, resized, updated):
        self.send, self.resized, self.updated = send, resized, updated
        self.lock = threading.Lock()
        self.buffer = bytearray()
        self.width = self.height = 0
        self.pixels = bytearray()
        self.ready = False
        self.watched = True     # by someone, see watch()
        self.waiting = None
        self.moving_until = self.last_awake = 0
        self.protocol = self.run()
        self.need = next(self.protocol)

    def feed(self, data):
        self.buffer += data
        position = 0
        while len(self.buffer) - position >= self.need:
            part = bytes(memoryview(self.buffer)[position:position + self.need])
            position += self.need
            self.need = self.protocol.send(part)
        del self.buffer[:position]

    def run(self):
        """A generator that yields the number of bytes it wants next"""
        yield 12
        self.send(b"RFB 003.008\n")
        count, = yield 1
        if not count:
            size, = struct.unpack(">I", (yield 4))
            raise ConnectionError((yield size).decode("utf-8", "replace"))
        yield count
        self.send(b"\1")                                # No password
        if (yield 4) != bytes(4):
            raise ConnectionError("QEMU refused the screen connection")
        self.send(b"\1")
        width, height = struct.unpack(">HH", (yield 4))
        yield 16
        size, = struct.unpack(">I", (yield 4))
        if size:
            yield size
        self.send(b"\0\0\0\0" + PIXEL_FORMAT +
                  struct.pack(">BxHii", 2, 2, RAW, DESKTOP_SIZE))
        self.resize(width, height)
        self.ready = True
        self.ask(False)
        while True:
            kind, = yield 1
            if kind == 0:
                yield from self.update()
            elif kind == 1:                             # Colour map
                _, count = struct.unpack(">xHH", (yield 5))
                if count:
                    yield count * 6
            elif kind == 3:                             # Clipboard
                size, = struct.unpack(">3xi", (yield 7))
                if size:
                    yield abs(size)
            elif kind != 2:                             # 2 is the bell
                raise ConnectionError(f"Unknown screen message {kind}")

    def update(self):
        count, = struct.unpack(">xH", (yield 3))
        resized = False
        for _ in range(count):
            x, y, w, h, encoding = struct.unpack(">HHHHi", (yield 12))
            if encoding == DESKTOP_SIZE:
                self.resize(w, h)
                resized = True
            elif encoding != RAW:
                raise ConnectionError(f"Unknown screen encoding {encoding}")
            elif w and h:
                self.draw(x, y, w, h, (yield w * h * 4))
        self.ask(not resized)
        self.moving_until = time.monotonic() + 1
        self.updated()

    def draw(self, x, y, w, h, data):
        stride = self.width * 4
        start = y * stride + x * 4
        if x + w > self.width or y + h > self.height:
            raise ConnectionError("Screen update outside of the screen")
        with self.lock:
            if w == self.width:
                self.pixels[start:start + len(data)] = data
                return
            source = memoryview(data)
            for row in range(h):
                self.pixels[start:start + w * 4] = \
                    source[row * w * 4:(row + 1) * w * 4]
                start += stride

    def resize(self, width, height):
        with self.lock:
            self.width, self.height = width, height
            self.pixels = bytearray(width * height * 4)
        self.resized(width, height)

    def request(self, incremental):
        self.send(struct.pack(">BBHHHH", 3, incremental, 0, 0, self.width,
                              self.height))

    def ask(self, incremental):
        """Request the next update, but only once there is a use for it"""
        with self.lock:
            if not self.watched:
                self.waiting = incremental
                return
        self.request(incremental)

    def watch(self, watched):
        """QEMU sends nothing for a screen that nobody looks at"""
        with self.lock:
            self.watched = watched
            waiting = self.waiting if watched else None
            if watched:
                self.waiting = None
        if waiting is not None:
            self.request(waiting)

    def pointer(self, x, y, down):
        if self.ready:
            self.moving_until = time.monotonic() + 1
            self.send(struct.pack(">BBHH", 5, down, x, y))

    def stay_awake(self, now):
        """Call this for every frame that could be shown.

        QEMU adds 50 ms to the time between its looks at the picture each time
        that it finds no change, up to 3 s. That makes animations jerky and
        delays the first change after a pause. Any input message ends it, and
        an empty clipboard is one that the guest does not see.
        """
        if self.ready and self.watched and (
                now < self.moving_until or now > self.last_awake + 0.1):
            self.last_awake = now
            self.send(struct.pack(">B3xI", 6, 0))
