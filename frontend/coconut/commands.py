"""The commands of the console. Names are those of GDB, and many of WinDbg."""
import re

from PySide6.QtCore import QTimer

from . import arm, ce, symbols
from .execution import KINDS, Problem, capital

MOST_BYTES = 0x1000
MOST_FOUND = 100
MOST_TRIES = 20

# (names, what comes after them, explanation, method)
COMMANDS = (
    ("Stop and go on", (
        ("pause", "", "Stop all cores", "pause"),
        ("g c", "", "Go on", "go"),
        ("s t", "[COUNT]", "Do one instruction, or several", "step"),
        ("n p", "", "The same, but do a call as a whole", "over"),
        ("o gu finish", "", "Go on until this function returns", "leave"),
        ("until", "PLACE", "Go on until this thread is there", "until"))),
    ("Breakpoints", (
        ("b bp", "PLACE [in PROGRAM] [if CONDITION] [log]",
         "Stop when code runs. With log: only write a line", "break_at"),
        ("w ba", "PLACE [1|2|4|…] [r|w|rw] [in PROGRAM] [if CONDITION] [log]",
         "Stop when memory is written, or read", "watch"),
        ("bl", "", "List them", "list_breakpoints"),
        ("bc", "NUMBER… | all", "Remove", "clear"),
        ("bd", "NUMBER… | all", "Switch off", "disable"),
        ("be", "NUMBER… | all", "Switch on", "enable"))),
    ("Where it is", (
        ("bt k", "[all | THREAD]", "How it got there", "backtrace"),
        ("f", "NUMBER", "Choose a line of that list", "frame"),
        ("core", "NUMBER", "Choose another core", "core"),
        ("r", "", "Registers", "registers"),
        ("threads", "[PROGRAM]", "All threads and what they wait in",
         "threads"),
        ("programs", "", "All programs", "programs"),
        ("lm", "[TEXT]", "Modules of the program", "list_modules"))),
    ("Memory", (
        ("dd x", "PLACE [BYTES]", "Show as 32 bits", "words"),
        ("db", "PLACE [BYTES]", "Show as bytes", "bytes"),
        ("du", "PLACE", "Show as text", "text"),
        ("u", "[PLACE] [COUNT]", "Show as code", "code"),
        ("go", "PLACE", "Show in the Debugger tab", "show"),
        ("? =", "VALUE", "Calculate", "value"),
        ("in", "[PROGRAM]", "Whose memory is meant from now on", "choose"))),
    ("Names", (
        ("ln", "PLACE", "What is there", "what"),
        ("find", "TEXT", "Names with this text, * for anything", "find"),
        ("name", "PLACE [NAME]", "Give a place your own name", "name"),
        ("symbols", "MODULE [FILE]", "Names from a map file, a CSV table of "
         "Ghidra, or lines with address and name", "symbols"))),
)
NAMES = {name: (method, usage) for _, group in COMMANDS
         for names, usage, _, method in group for name in names.split()}
REPEATED = ("step", "over", "words", "bytes", "code")


class Commands:
    def __init__(self, debugger, show):
        self.debugger = debugger
        self.show_place = show      # (address, name of a program)
        self.program = ""           # chosen with "in"
        self.last = ""
        self.next = {}              # where dd and so on go on

    def do(self, line):
        """Run one line. An empty one repeats some commands"""
        line = line.strip()
        if not line:
            name = self.last.split(maxsplit=1)[0] if self.last else ""
            method = NAMES.get(name, ("",))[0]
            if method not in REPEATED:
                return
            line = name if method in self.next else self.last
        self.last = line
        self.out(f"> {line}")
        parts = re.match(r"([?=]|\S+)\s*(.*)", line)
        name, rest = parts[1].lower(), parts[2]
        try:
            if name in ("help", "h"):
                self.help()
                return
            if name not in NAMES:
                raise Problem(f"There is no command {name}. Try help")
            if not self.debugger.session.qmp_ready and \
                    name not in ("bl", "bc", "bd", "be"):
                raise Problem("The IHU is off")
            method, usage = NAMES[name]
            if rest and not usage:
                raise Problem(f"{name} takes nothing after it")
            if not rest and usage and not usage.startswith("["):
                raise Problem(f"Usage: {name} {usage}")
            getattr(self, method)(rest)
        except Problem as problem:
            self.out(str(problem))

    def out(self, *lines):
        if lines:
            self.debugger.say(*lines, quiet=True)

    def help(self):
        for title, group in COMMANDS:
            lines = [title]
            for names, usage, explanation, _ in group:
                left = f"{names.replace(' ', ', ')} {usage}"
                lines += [f"  {left:<32} {explanation}"] if len(left) < 32 \
                    else [f"  {left}", " " * 35 + explanation]
            self.out(*lines)
        self.out(
            "A PLACE is an address, coredll.dll + 1234, coredll!CreateFileW, a "
            "register",
            "or a sum of these. [r0 + 8] is the word stored there, b[…] a "
            "byte, h[…] 16 bits.",
            "Numbers are hexadecimal. Enter alone repeats s, n, dd, db and u.")

    # What the commands are about

    @property
    def process(self):
        if self.program:
            return self.find_program(self.program)
        context = self.debugger.context
        return context and context.process

    def find_program(self, name):
        wanted = name.lower().removesuffix(".exe")
        for process in self.debugger.windows.processes:
            if process.name.lower().removesuffix(".exe") == wanted:
                return process
        raise Problem(f"{name} does not run")

    def run(self, work, done, process=None, again=None):
        """done(result), or the reason why there is none is shown"""
        context = self.debugger.context
        self.debugger.run(
            work, lambda result: self.out(str(result))
            if isinstance(result, Problem) else self.finish(done, result),
            process or self.process, max(context.core, 0) if context else 0,
            again or self.lost)

    def lost(self):
        self.out("Not finished, as the IHU went on or stopped meanwhile. "
                 "Try again")

    def finish(self, done, result):
        try:
            done(result)
        except Problem as problem:
            self.out(str(problem))

    def with_programs(self, then):
        """Names need the lists, which are not read all the time"""
        def known():
            self.finish(lambda _: then(), None)

        if self.debugger.windows.processes and self.debugger.paused:
            known()
        else:
            self.debugger.refresh(known)

    def at(self, text, done, process=None):
        """done(address, process) for a PLACE"""
        tries = 0

        def again():
            # Such as a breakpoint that is set just after going on
            nonlocal tries
            tries += 1
            if tries < MOST_TRIES:
                QTimer.singleShot(20, self.debugger, known)
            else:
                self.lost()

        def known():
            self.finish(look, None)

        def look(_):
            where = process or self.process
            # The name of a program also says whose addresses are meant
            first = re.match(r"\s*([\w.\-]+)\s*(?:$|[!+\-])", text)
            if first and not process:
                try:
                    where = self.find_program(first[1])
                except Problem:
                    pass

            def work():
                address = yield from self.debugger.evaluate(
                    text, self.debugger.context, where)
                owner = where
                found = self.debugger.windows.find(address, owner)
                if not found and (not owner or owner.kernel):
                    # A library is at the same address in all programs
                    owner = next((
                        p for p in self.debugger.windows.processes
                        if any(m.base <= address < m.base + m.size
                               for m in p.modules)), None)
                if owner and address < ce.KERNEL:
                    yield owner     # for what is read from now on
                yield from self.debugger.learn(address, owner)
                return address, owner

            self.run(work(), lambda found: done(*found), where,
                     again)

        self.with_programs(known)

    # Stop and go on

    def pause(self, _):
        if self.debugger.paused:
            raise Problem("It is paused already")
        self.debugger.pause()

    def go(self, _):
        # After a restart it can stand still without anything to show
        if self.debugger.session.state_name != "Paused":
            self.debugger.need_pause_only()
        self.debugger.go_on()

    def step(self, rest):
        self.debugger.step(self.number(rest or "1"))

    def over(self, _):
        self.debugger.step_over()

    def leave(self, _):
        self.debugger.step_out()

    def until(self, rest):
        self.debugger.need_pause()
        self.at(rest, lambda address, process: self.debugger.run_to(
            address, 0, process))

    @staticmethod
    def number(text, base=10):
        try:
            return int(text, base)
        except ValueError:
            raise Problem(f"Not a number: {text}") from None

    # Breakpoints

    def break_at(self, rest, kind="x", size=4):
        parts = re.fullmatch(
            r"(.+?)(?:\s+in\s+(\S+))?(?:\s+if\s+(.+?))?(\s+log)?", rest)
        place, program, condition, log = parts.groups()
        more = {}
        if condition:
            self.debugger.tokens(condition)
            more["condition"] = condition
        if log:
            more["go_on"] = True

        def add():
            process = self.find_program(program) if program else None
            absent = re.fullmatch(
                r"\s*([\w.\-]+\.(?:exe|dll|cpl))\s*(?:\+\s*([0-9a-f]+))?\s*",
                place, re.IGNORECASE)
            if absent and not self.is_there(absent[1]):
                done(self.debugger.add(
                    process=process, kind=kind, size=size, module=absent[1],
                    offset=int(absent[2] or "0", 16), only=bool(program),
                    **more))
                self.out("It waits until that module is there")
                return
            self.at(place, lambda address, owner: done(self.debugger.add(
                address, owner, kind, size, only=bool(program), **more)),
                process)

        def done(entry):
            self.out(self.breakpoint_line(entry))

        self.with_programs(add)

    def is_there(self, name):
        return any(m.name.lower() == name.lower()
                   for p in self.debugger.windows.processes
                   for m in [p.program] + p.modules)

    def watch(self, rest):
        parts = re.fullmatch(
            r"(.+?)(?:\s+(\d+))?(?:\s+(rw|r|w))?((?:\s+in\s+\S+)?"
            r"(?:\s+if\s+.+?)?(?:\s+log)?)", rest)
        place, size, access, more = parts.groups()
        size = int(size or 4)
        if not 0 < size <= MOST_BYTES:
            raise Problem(f"The size can be 1 to {MOST_BYTES}")
        self.break_at(place + more, {"r": "r", "rw": "a"}.get(access, "w"),
                      size)

    def breakpoint_line(self, entry):
        parts = [f"  {entry['number']}  {entry['label']}"]
        if entry["kind"] != "x":
            parts[0] += f", {entry['size']} bytes"
            parts.append(KINDS[entry["kind"]].lower())
        if entry["process"]:
            parts.append(f"in {entry['process']}")
        if entry.get("condition"):
            parts.append(f"if {entry['condition']}")
        if entry.get("go_on"):
            parts.append("only a line in the log")
        if not entry["on"]:
            parts.append("off")
        elif self.debugger.waiting(entry):
            parts.append("waits for its module")
        return ", ".join(parts)

    def list_breakpoints(self, _):
        self.out(*[self.breakpoint_line(b)
                   for b in self.debugger.breakpoints] or
                 ["There are none"])

    def chosen(self, rest):
        if rest == "all":
            return list(self.debugger.breakpoints)
        found = []
        for text in rest.replace(",", " ").split():
            entry = self.debugger.numbered(self.number(text))
            if not entry:
                raise Problem(f"There is no breakpoint {text}")
            found.append(entry)
        return found

    def clear(self, rest):
        self.debugger.remove(*self.chosen(rest))

    def disable(self, rest):
        for entry in self.chosen(rest):
            self.debugger.switch(entry, False)

    def enable(self, rest):
        for entry in self.chosen(rest):
            self.debugger.switch(entry, True)

    # Where it is

    def backtrace(self, rest):
        self.debugger.need_pause_only()
        if not rest:
            self.debugger.need_pause()
            context = self.debugger.context
            self.out(capital(context.title),
                     *self.debugger.frame_lines(context))
        elif rest == "all":
            for core in range(self.debugger.cores):
                self.debugger.look(core, self.trace)
        else:
            self.find_thread(self.number(rest, 16), self.trace)

    def trace(self, context):
        self.run(self.debugger.trace(context), lambda _: self.out(
            capital(context.title), *self.debugger.frame_lines(context)),
            context.process)

    def find_thread(self, number, done):
        def work():
            for process in self.debugger.windows.processes:
                for context, running in (
                        yield from self.debugger.threads(process)):
                    if context.thread == number:
                        if running:
                            raise Problem("A core runs it. Use bt all")
                        return context
            raise Problem(f"There is no thread {number:08X}")

        self.run(work(), done)

    def frame(self, rest):
        self.debugger.need_pause_only()
        number = self.number(rest)
        if not 0 <= number < len(self.debugger.context.frames):
            raise Problem(f"There is no line {number}")
        self.debugger.choose_frame(number)
        self.out(self.frame_line(number))

    def frame_line(self, number):
        frame = self.debugger.context.frames[number]
        return f"  #{number:<3} {frame.pc:08X}  " + \
            self.debugger.frame_text(frame)

    def core(self, rest):
        self.debugger.need_pause_only()
        self.debugger.choose_core(self.number(rest))

    def registers(self, _):
        self.debugger.need_pause_only()
        self.out(*self.debugger.register_lines(self.debugger.context))

    def threads(self, rest):
        self.debugger.need_pause_only()
        process = self.find_program(rest) if rest else \
            self.debugger.context.owner or self.process
        if not process:
            raise Problem("Say of which program")

        def work():
            lines = [f"Threads of {process.name}"]
            for context, running in (
                    yield from self.debugger.threads(process)):
                yield from self.debugger.trace(context, 12)
                # The first place in the program itself says the most
                frames = [f for f in context.frames if f.pc < ce.KERNEL] or \
                    context.frames
                names = [self.debugger.frame_text(f) for f in frames[:1]]
                names += [self.debugger.frame_text(f) for f in (
                    [f for f in frames[1:] if self.of_program(f)] or
                    frames[1:])[:1]]
                lines.append(f"  {context.thread:08X}  " + (
                    "a core runs it" if running else "  ←  ".join(names)))
            return lines

        self.run(work(), lambda lines: self.out(*lines), process)

    def of_program(self, frame):
        found = self.debugger.windows.find(frame.pc, frame.process)
        return found and found.name == frame.process.name

    def programs(self, _):
        self.with_programs(lambda: self.out(*[
            f"  {p.id:08X}  {p.name}"
            for p in self.debugger.windows.processes]))

    def list_modules(self, rest):
        def known():
            found = [m for m in self.debugger.modules(self.process)
                     if rest.lower() in m.name.lower()]
            self.out(*[f"  {m.base:08X}  {m.size:>8X}  {m.name}"
                       for m in found] or ["There are none"])

        self.with_programs(known)

    # Memory

    def place_and_count(self, rest, count):
        """The last word is a number if there is one before it that ends a
        value"""
        parts = re.fullmatch(r"(.*[\w\])\"])\s+([0-9a-fA-F]+)", rest)
        if parts:
            return parts[1], int(parts[2], 16)
        return rest, count

    def dump(self, method, rest, count, show):
        if not rest:
            if method not in self.next:
                raise Problem("Say where")
            rest, count = self.next[method]
        else:
            rest, count = self.place_and_count(rest, count)
        count = min(max(count, 1), MOST_BYTES)

        def known(address, process):
            def work():
                if process:
                    yield process
                data = b""
                while len(data) < count:
                    # Up to the end of what can be read
                    size = min(count - len(data), 0x1000 - (
                        address + len(data)) % 0x1000)
                    part = yield address + len(data), size
                    if not part:
                        break
                    data += part
                if not data:
                    raise Problem(f"Nothing can be read at {address:08X}")
                if show == self.code_rows:
                    return (yield from show(address, data, process))
                return show(address, data)

            self.next[method] = f"{address + count:08X}", count
            self.run(work(), lambda lines: self.out(*lines), process)

        self.at(rest, known)

    @staticmethod
    def characters(data):
        return "".join(chr(c) if 32 <= c < 127 else "." for c in data)

    def words(self, rest):
        self.dump("words", rest, 64, lambda address, data: [
            f"  {address + i:08X}  " + " ".join(
                f"{w:08X}" for w in arm.words_of(data[i:i + 16])).ljust(37) +
            self.characters(data[i:i + 16]) for i in range(0, len(data), 16)])

    def bytes(self, rest):
        self.dump("bytes", rest, 64, lambda address, data: [
            f"  {address + i:08X}  " + data[i:i + 16].hex(" ").upper().ljust(
                49) + self.characters(data[i:i + 16])
            for i in range(0, len(data), 16)])

    def text(self, rest):
        def show(_, data):
            wide = len(data) > 1 and not data[1]
            text = data[:len(data) & ~1].decode("utf-16-le", "replace") \
                if wide else data.decode("latin-1")
            return [f"  “{text.partition(chr(0))[0]}”"]

        self.dump("text", rest, 512, show)

    def code(self, rest):
        if not rest and "code" not in self.next:
            rest = "pc"
        place, count = self.place_and_count(rest, 0) if rest else ("", 0)
        if place:
            rest = f"{place} {(count or 16) * 4:x}"
        self.dump("code", rest, 64, self.code_rows)

    def code_rows(self, address, data, process):
        rows = yield from self.debugger.show_code(address & ~3, data, process)
        lines, function = [], None
        for row, name in rows:
            if name and name != function:
                lines.append(f"{name}:")
                function = name
            lines.append("  " + self.debugger.show_line(*row))
        return lines

    def show(self, rest):
        self.at(rest, lambda address, process: self.show_place(
            address, process.name if process and address < ce.KERNEL else ""))

    def value(self, rest):
        def known():
            def work():
                return (yield from self.debugger.evaluate(
                    rest, self.debugger.context, self.process))

            def show(value):
                signed = value - (value >> 31 << 32)
                self.out(f"  {value:08X}  {value}" +
                         (f"  {signed}" if signed < 0 else ""))

            self.run(work(), show)

        self.with_programs(known)

    def choose(self, rest):
        def known():
            self.program = self.find_program(rest).name if rest else ""
            self.out(f"Memory of {self.program}" if rest else
                     "Memory of what the core runs")

        self.with_programs(known)

    # Names

    def what(self, rest):
        def show(address, process):
            module = self.debugger.windows.find(address, process)
            if not module:
                self.out(f"  {address:08X}  is in no module")
                return
            table = self.debugger.symbols.table(module)
            offset = address - module.base
            self.out(f"  {address:08X}  " +
                     self.debugger.describe(address, process),
                     f"            {module.name} + {offset:X}")
            found = table.nearest(offset)
            name = found and table.names.get(offset - found[1])
            if name and symbols.full(name) != symbols.short(name):
                self.out(f"            {symbols.full(name)}")

        self.at(rest, show)

    def find(self, rest):
        module, _, text = rest.rpartition("!")
        wanted = re.compile(".*".join(
            re.escape(part) for part in text.split("*")), re.IGNORECASE)

        def known():
            process = self.process
            if module.lower().endswith(".exe"):
                process = self.find_program(module)
            modules = self.debugger.modules(process)
            stem = module.lower()
            modules = [m for m in modules if not module or stem in (
                m.name.lower(), m.name.lower().rpartition(".")[0])]
            if not modules:
                raise Problem(f"There is no module {module}")

            def work():
                lines = []
                for m in modules:
                    table = yield from self.debugger.symbols.load(m)
                    for offset in table.order:
                        if wanted.search(table.name(offset)):
                            lines.append(f"  {m.base + offset:08X}  {m.name}!"
                                         f"{table.name(offset)}")
                            if len(lines) == MOST_FOUND:
                                return lines + ["  and more"]
                return lines or ["There are none"]

            self.run(work(), lambda lines: self.out(*lines), process)

        self.with_programs(known)

    def name(self, rest):
        place, _, name = rest.rpartition(" ")
        if not place:
            place, name = rest, ""

        def known(address, process):
            module = self.debugger.windows.find(address, process)
            if not module:
                raise Problem(f"{address:08X} is in no module")
            offset = address - module.base
            self.debugger.set_name(module, offset, name)
            self.out(f"  {address:08X}  " +
                     self.debugger.describe(address, process))

        self.at(place, known)

    def symbols(self, rest):
        name, _, path = rest.partition(" ")

        def known():
            modules = {(m.name.lower(), m.base): m
                       for p in self.debugger.windows.processes
                       for m in [p.program] + p.modules
                       if name.lower() in (m.name.lower(), m.name.lower(
                           ).rpartition(".")[0])}
            if not modules:
                raise Problem(f"{name} is not loaded")
            for module in modules.values():
                self.out(self.debugger.set_file(module,
                                                path.strip().strip('"')))

        self.with_programs(known)
