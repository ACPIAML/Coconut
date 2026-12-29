"""Stops the IHU at breakpoints, steps through its code, and finds out how it
got there.

QEMU stops all cores at once. It has the breakpoints as text in a property of an
object, see qemu/hw/arm/volvo_ihu_break.c. Conditions are checked here: if one is
not met, the IHU goes on at once, which takes some milliseconds.
"""
from dataclasses import dataclass, field
import re
import struct

from PySide6.QtCore import QObject, QTimer, Signal

from . import arm, ce, memory, symbols

POLL = 1000                 # ms: programs start, and get their breakpoints
STEP_TIME = 1000            # ms, then a step has not ended
MOST_FRAMES = 100
VECTORS = 0xffff0000
KINDS = {"x": "Runs", "w": "Is written", "r": "Is read",
         "a": "Is read or written"}

# The record that the kernel keeps on the stack of a thread for a call from a
# program, and what that needs after it
RECORD_NEXT, RECORD_RETURN, RECORD_SP, RECORD_FLAGS, RECORD_PROCESS, \
    RECORD_REGISTERS, RECORD_SIZE = 0x38, 0x3c, 0x40, 0x44, 0x48, 0x60, 0x80
FROM_PROGRAM = 1                                    # a flag


class Problem(Exception):
    """Shown to the user as it is"""


@dataclass
class Context:
    """What a core or a thread is doing"""
    core: int                   # -1: a thread that has none
    regs: list                  # R0 to PC
    psr: int
    process: object = None      # whose memory is in place, as ce.Process
    owner: object = None        # the one that the thread is of
    thread: int = 0             # its number
    record: int = 0             # address of the last call into the kernel
    frames: list = field(default_factory=list)

    @property
    def title(self):
        parts = [f"core {self.core}"] if self.core >= 0 else []
        if self.owner:
            parts.append(self.owner.name)
        if self.thread:
            parts.append(f"thread {self.thread:08X}")
        return ", ".join(parts)


@dataclass
class Frame:
    pc: int
    sp: int
    process: object
    regs: list
    entered: str = ""           # what comes between it and the one before
    look_at: int = 0            # for the name: inside the calling instruction


@dataclass
class Hit:
    kind: str                   # break, watch or step
    core: int
    pc: int
    number: int = 0             # of the breakpoint, 0: only for one stop
    address: int = 0
    access: str = ""


def parse_hits(text):
    hits = []
    for line in (text or "").splitlines():
        kind, core, *rest = line.split()
        if kind == "break":
            hits.append(Hit(kind, int(core), int(rest[1], 16), int(rest[0])))
        elif kind == "watch":
            hits.append(Hit(kind, int(core), int(rest[1], 16), int(rest[0]),
                            int(rest[2], 16), rest[3]))
        elif kind == "step":
            hits.append(Hit(kind, int(core), int(rest[0], 16)))
    return hits


class Debugger(QObject):
    changed = Signal()          # the breakpoints
    stopped = Signal()          # stands still, and the context is known
    resumed = Signal()
    hit = Signal()              # it is a breakpoint that has stopped it
    programs_known = Signal()   # the lists were read again

    def __init__(self, session):
        super().__init__(session)
        self.session = session
        self.poll = QTimer(self, interval=POLL)
        self.poll.timeout.connect(self.look_for_programs)
        self.late = QTimer(self, interval=STEP_TIME, singleShot=True)
        self.late.timeout.connect(lambda: self.session.execute("stop"))
        self.symbols = None
        self.reset()

    # The run

    def reset(self):
        """Nothing is known about a new run"""
        self.windows = ce.Windows(self.session)
        self.symbols = symbols.Symbols(self.session.machine)
        self.cores = 1
        self.missing = False    # QEMU is too old
        self.sent = None        # the breakpoints that QEMU has
        self.places = {}        # number: [(address, page table)]
        self.asked_to_pause = False
        self.steps_left = 0
        self.leave()

    def leave(self):
        """It runs, so what was read is old"""
        self.spaces = {}        # page table: memory.Space
        self.round = object()   # answers to older questions are dropped
        self.still = False      # for the debugger, or for everybody
        self.windows.space = None
        self.expected_hit = False
        self.context = None     # of what the user looks at
        self.frame = 0
        self.purpose = ""       # of a step: "step" or "skip"
        self.temporary = None
        self.to_skip = []
        self.late.stop()

    @property
    def board(self):
        return self.session.library.boards.get(
            self.session.machine.board, {}).get("execution")

    @property
    def available(self):
        return bool(self.board) and not self.missing and \
            self.session.qmp_ready and not self.session.task

    @property
    def paused(self):
        return self.context is not None

    @property
    def breakpoints(self):
        return self.session.machine.breakpoints

    def connected(self):
        def counted(cores, _):
            self.cores = len(cores or ()) or 1

        self.session.execute("query-cpus-fast", counted)
        self.send()
        self.poll.start()

    def ended(self):
        self.poll.stop()
        was_paused = self.paused
        self.leave()
        self.places = {}
        if was_paused:
            self.resumed.emit()
        self.changed.emit()

    def restarted(self):
        """The memory has something else now, but QEMU is the same"""
        missing, cores, sent = self.missing, self.cores, self.sent
        self.reset()
        self.missing, self.cores, self.sent = missing, cores, sent
        self.send()
        self.changed.emit()

    def look_for_programs(self):
        if self.available and self.session.state_name == "Running" and \
                any(b["on"] for b in self.breakpoints):
            self.refresh()

    def refresh(self, done=None):
        """Reads the lists of programs. done() is called at the end"""
        if self.windows.busy:
            self.send()         # what is known so far
            if done:
                QTimer.singleShot(50, self, lambda: self.refresh(done))
            return
        windows = self.windows

        def read(_):
            if windows is self.windows:
                self.send()
                self.programs_known.emit()
                if done:
                    done()

        windows.refresh(self.cores, read)

    # Reading what the breakpoints need

    def space(self, process, core=0):
        table = process.table if process and not process.kernel else None
        key = table if table is not None else ("core", core)
        if key not in self.spaces:
            self.spaces[key] = memory.Space(self.session, max(core, 0), table)
        return self.spaces[key]

    def run(self, work, done=lambda _: None, process=None, core=0,
            lost=lambda: None):
        """Runs a generator that yields (address, size). It can also yield a
        Process, to go on in the memory of that one. done(result) is called
        at the end, or lost() if the IHU has gone on or stopped meanwhile"""
        started, place = self.round, [self.space(process, core)]
        if not self.still:
            place = [memory.Space(self.session, core, place[0].table)]
            self.spaces = {}

        def ask(address, size, reply):
            if started is self.round:
                place[0].ask(address, size, reply)
            else:
                lost()

        def switching():
            answer = None
            while True:
                try:
                    wanted = work.send(answer)
                except StopIteration as end:
                    return end.value
                except Problem as problem:
                    return problem
                if isinstance(wanted, ce.Process):
                    place[0] = self.space(wanted, core)
                    answer = None
                else:
                    answer = yield wanted

        def finished(result):
            if started is self.round:
                done(result)
            else:
                lost()

        memory.run(switching(), ask, finished)

    def words(self, address, count):
        data = yield address, count * 4
        if data is None:
            raise Problem(f"Nothing can be read at {address:08X}")
        return struct.unpack(f"<{count}I", data)

    def look(self, core, done):
        """done(Context) for a core that stands still"""
        started = self.round

        def got_registers(values, error):
            if started is not self.round:
                return
            names = [f"R{i}" for i in range(13)] + ["SP", "LR", "PC"]
            context = Context(core, [values.get(n, 0) for n in names],
                              values.get("PSR", 0))

            def got_programs(found):
                if started is not self.round:
                    return
                context.process, context.owner = found
                self.run(self.look_at_thread(context),
                         lambda _: done(context), context.process, core)

            self.windows.look(core, got_programs)

        memory.read_registers(self.session, core, got_registers)

    def look_at_thread(self, context):
        data = self.windows.records.get(context.core)
        if not data:
            return
        thread, = yield from self.words(data + ce.CURRENT_THREAD, 1)
        yield from self.look_at_record(context, thread)

    def look_at_record(self, context, thread):
        if thread < ce.KERNEL:
            return
        words = yield from self.words(thread, ce.THREAD_ID // 4 + 1)
        context.record = words[ce.THREAD_CALL // 4]
        context.thread = words[ce.THREAD_ID // 4]
        owner = self.process_at(words[ce.THREAD_OWNER // 4])
        context.owner = owner or context.owner

    def process_at(self, address):
        return next((p for p in self.windows.processes
                     if p.address == address), None)

    # Where it is

    def describe(self, address, process):
        module = self.windows.find(address, process)
        return self.symbols.describe(module, address) if module else ""

    def learn(self, address, process):
        """Read what is needed for the name of an address. Returns the module,
        its Table and the Function there. Each can be None"""
        module = self.windows.find(address, process)
        if not module:
            return None, None, None
        table = yield from self.symbols.load(module)
        function = yield from table.look_up(address - module.base)
        return module, table, function

    def trace(self, context, most=MOST_FRAMES):
        """Fills context.frames. A generator, see run()"""
        regs, process = list(context.regs), context.process
        if process:
            yield process
        record, entered, first = context.record, "", True
        frames = context.frames = []
        while len(frames) < most:
            pc = regs[arm.PC] & ~1
            # A call can be the last instruction of a function
            look_at = pc if first else pc - 4 & arm.WORD
            module, _, function = yield from self.learn(look_at, process)
            if not module and not first:
                break
            frames.append(Frame(pc, regs[arm.SP], process, list(regs),
                                entered, look_at))
            entered = ""
            before = regs[arm.PC], regs[arm.SP]
            if record and record <= regs[arm.SP] < record + RECORD_SIZE and \
                    pc >= ce.KERNEL:
                # This is where the kernel lets a function do what a program
                # has asked for
                words = yield record, RECORD_SIZE
                if not words:
                    break
                words = arm.words_of(words)
                regs[4:12] = words[RECORD_REGISTERS // 4:][:8]
                regs[arm.SP] = words[RECORD_SP // 4]
                regs[arm.PC] = words[RECORD_RETURN // 4]
                record = words[RECORD_NEXT // 4]
                if words[RECORD_FLAGS // 4] & FROM_PROGRAM:
                    process = self.process_at(
                        words[RECORD_PROCESS // 4]) or process
                    entered = f"called by {process.name}" if process else ""
                    if process:
                        yield process
            elif context.psr & 0x20 and first or \
                    not first and regs[arm.PC] & 1:
                break           # Thumb
            elif function:
                try:
                    regs[arm.PC] = pc
                    yield from arm.unwind(module.base + function.start,
                                          function.prologue, regs)
                except arm.Lost:
                    break
            elif first:
                # Small functions that keep nothing are in no table. This is
                # also what is left of a jump to nowhere
                regs[arm.PC] = regs[arm.LR]
            else:
                break
            first = False
            if (regs[arm.PC], regs[arm.SP]) == before or \
                    regs[arm.PC] < 0x1000:
                break
            if not entered and regs[arm.SP] < before[1]:
                break
        return frames

    def code_line(self, context):
        """The instruction at the start of a context, as text"""
        pc = context.regs[arm.PC] & ~3
        data = yield pc, 4
        if not data:
            return f"{pc:08X}  cannot be read"
        return self.show_line(*symbols.show_code(
            data, pc, lambda a: self.describe(a, context.process))[0])

    @staticmethod
    def show_line(address, name, operands, comment):
        return f"{address:08X}  {name:<7} {operands:<28} {comment}".rstrip()

    def frame_text(self, frame):
        # The name is that of the call, and the distance that of the return
        text = self.describe(frame.look_at, frame.process)
        distance = frame.pc - frame.look_at
        if text and distance:
            head, plus, offset = text.rpartition(" + ")
            text = f"{head} + {int(offset, 16) + distance:X}" if plus else \
                f"{text} + {distance:X}"
        if frame.pc >= VECTORS:
            return "the vectors for interrupts and exceptions"
        return text or "unknown"

    def frame_lines(self, context):
        lines = []
        for i, frame in enumerate(context.frames):
            if frame.entered:
                lines.append(f"       {frame.entered}")
            lines.append(f"  #{i:<3} {frame.pc:08X}  "
                         f"{self.frame_text(frame)}")
        return lines

    @staticmethod
    def register_lines(context):
        names = [f"R{i}" for i in range(13)] + ["SP", "LR", "PC"]
        cells = [f"{n:<3} {v:08X}" for n, v in zip(names, context.regs)]
        return ["  " + "   ".join(cells[i:i + 4]) for i in range(0, 16, 4)] + \
            [f"  PSR {context.psr:08X}"]

    def threads(self, process):
        """[(Context, whether a core runs it)] of all threads of a program. A
        generator"""
        end = process.address + ce.THREADS
        address, _ = yield from self.words(end, 2)
        running = []
        for data in self.windows.records.values():
            running += yield from self.words(data + ce.CURRENT_THREAD, 1)
        found = []
        while address != end and len(found) < ce.MOST:
            if address < ce.KERNEL:
                raise Problem("The list of threads has changed")
            words = yield from self.words(address, ce.THREAD_SIZE // 4)
            psr, *regs = words[ce.THREAD_REGISTERS // 4:]
            context = Context(
                -1, regs, psr,
                self.process_at(words[ce.THREAD_SEES // 4]) or process,
                process, words[ce.THREAD_ID // 4],
                words[ce.THREAD_CALL // 4])
            found.append((context, address in running))
            address = words[0]
        return found

    # Stopping. The session calls these for the events of QEMU

    def machine_stopped(self):
        """Returns False if this is none of the debugger's business"""
        self.late.stop()
        if not self.board or self.missing or self.session.task or \
                not self.session.qmp_ready:
            return False
        self.round = object()
        self.spaces = {}
        self.still = True
        self.windows.space = memory.Space(self.session, 0)
        self.session.execute("qom-get", self.got_hits, path=self.board["path"],
                             property="hits")
        return True

    def got_hits(self, text, error):
        if error:
            self.missing = True
            self.session.machine_paused()
            return
        purpose, self.purpose = self.purpose, ""
        hits = parse_hits(text)
        if purpose == "skip" and not self.asked_to_pause:
            # One core has left its breakpoint. It can be at the next one now
            hits = [h for hit in hits for h in (
                self.hits_at(hit) if hit.kind == "step" else [hit])]
            if not hits:
                self.skip_next()
                return
        self.check(hits, [], purpose)

    def hits_at(self, hit):
        """A core has done one step: the breakpoints where it is now"""
        found = [Hit("break", hit.core, hit.pc, n)
                 for n, places in self.places.items()
                 if self.kind_of(n) == "x" and
                 any(a == hit.pc for a, _ in places)]
        if self.temporary and self.temporary["address"] == hit.pc:
            found.append(Hit("break", hit.core, hit.pc, 0))
        return found

    def kind_of(self, number):
        found = self.numbered(number)
        return found and found["kind"]

    def numbered(self, number):
        return next((b for b in self.breakpoints if b["number"] == number),
                    None)

    def check(self, hits, kept, purpose):
        """Sort out the hits that count, one after the other"""
        if not hits:
            if kept or self.asked_to_pause or purpose == "step" or \
                    not self.expected_hit:
                self.stay(kept, purpose)
            else:
                self.go_on()
            return
        hit, *rest = hits
        self.expected_hit = True

        def decided(counts):
            self.check(rest, kept + [(hit, context)] * counts, purpose)

        context = None

        def got_context(found):
            nonlocal context
            context = found
            if hit.kind == "step":
                decided(True)
            elif not hit.number:
                t = self.temporary
                decided(bool(t) and t["thread"] == context.thread and
                        context.regs[arm.SP] >= t["sp"])
            else:
                self.check_condition(hit, context, decided)

        self.look(hit.core, got_context)

    def check_condition(self, hit, context, decided):
        found = self.numbered(hit.number)
        if not found or not found["on"]:
            decided(False)
            return

        def checked(result):
            if isinstance(result, Problem):
                self.say(f"The condition of breakpoint {hit.number} cannot be "
                         f"checked: {result}")
                result = True
            if result and found.get("go_on"):
                self.say(f"{self.reason(hit)}: {context.title}, " +
                         self.values(context))
                result = False
            decided(bool(result))

        if found.get("condition"):
            self.run(self.evaluate(found["condition"], context), checked,
                     context.process, hit.core)
        else:
            checked(True)

    @staticmethod
    def values(context):
        return " ".join(f"R{i}={context.regs[i]:08X}" for i in range(4)) + \
            f" LR={context.regs[arm.LR]:08X}"

    def reason(self, hit):
        if hit.kind == "step":
            return "Step"
        if not hit.number:
            return "Arrived"
        found = self.numbered(hit.number)
        what = f"Breakpoint {hit.number}"
        if hit.kind == "watch":
            verb = "written" if hit.access == "w" else "read"
            return f"{what}, {hit.address:08X} was {verb}"
        return f"{what} at {found['label']}" if found else what

    def stay(self, hits, purpose):
        """The user gets to see this one"""
        self.expected_hit = False
        by_user, self.asked_to_pause = self.asked_to_pause, False
        self.temporary = None
        self.to_skip = []
        if purpose == "step" and self.steps_left > 1 and hits and \
                not by_user:
            self.steps_left -= 1
            self.context = hits[0][1]
            self.step(self.steps_left)
            return
        unfinished = purpose == "step" and not hits
        self.steps_left = 0
        self.send()
        self.session.machine_paused()
        started = self.round

        def known():
            if started is not self.round:
                return
            if hits:
                hit, context = hits[0]
                if context.owner is None:
                    self.look(hit.core, lambda c: self.show(hits, c))
                else:
                    self.show(hits, context)
            else:
                self.look_at_all(0, [], unfinished)

        self.refresh(known)

    def look_at_all(self, core, found, unfinished):
        """Nothing was hit: the user has paused it"""
        if core < self.cores:
            self.look(core, lambda c: self.look_at_all(core + 1, found + [c],
                                                       unfinished))
            return
        # The most interesting one is probably that of a program
        chosen = next((c for c in found if c.owner and not c.owner.kernel),
                      found[0])

        def traced(_, rest=None):
            rest = list(found) if rest is None else rest
            if rest:
                self.run(self.trace(rest[0]), lambda _: traced(None, rest[1:]),
                         rest[0].process, rest[0].core)
                return
            lines = ["The step did not end, as the core waits for something"
                     if unfinished else "Paused"]
            for context in found:
                lines += [f"  {capital(context.title)}"] + \
                    self.frame_lines(context)
            self.settle(chosen, lines)

        traced(None)

    def show(self, hits, context):
        hit = hits[0][0]

        def work():
            yield from self.trace(context)
            yield from self.learn_target(context)
            line = yield from self.code_line(context)
            if hit.kind == "step":
                name = self.frame_text(context.frames[0])
                return [f"{line}", f"          {name}"]
            lines = [f"{self.reason(hit)}: {context.title}"]
            lines += [f"Also: {self.reason(h)}: {c.title}"
                      for h, c in hits[1:]]
            return lines + self.register_lines(context) + ["  " + line] + \
                self.frame_lines(context)

        def finished(lines):
            self.settle(context, lines, quiet=hit.kind == "step")
            if hit.number:
                self.hit.emit()

        self.run(work(), finished, context.process, context.core)

    def learn_target(self, context):
        """So that the line with the code can name where it goes"""
        pc = context.regs[arm.PC] & ~3
        data = yield pc, 4
        target = data and arm.branch_target(arm.words_of(data)[0], pc)
        if target:
            yield from self.learn(target, context.process)

    def settle(self, context, lines, quiet=False):
        self.context, self.frame = context, 0
        if isinstance(lines, Problem):
            lines = [str(lines)]
        self.say(*lines, quiet=quiet)
        self.stopped.emit()
        self.learn_classes(context)

    def learn_classes(self, context):
        """The names of virtual functions take longer: they are there for the
        next time, or if somebody looks at the list"""
        tables = []
        for frame in context.frames:
            module = self.windows.find(frame.look_at, frame.process)
            table = module and self.symbols.table(module)
            if table and not table.classes_read and table not in tables:
                tables.append(table)

        def next_one(_=None):
            if tables:
                self.run(self.symbols.load_classes(tables.pop()), next_one,
                         context.process, context.core)
            elif self.paused:
                self.stopped.emit()

        if tables:
            next_one()

    def machine_resumed(self):
        """Returns whether this is only a step, which nobody has to know"""
        self.round = object()
        self.spaces = {}
        self.still = False
        self.windows.space = None
        if self.purpose or self.expected_hit:
            return True
        was_paused = self.paused
        self.context = None
        if was_paused:
            self.resumed.emit()
        return False

    def say(self, *lines, quiet=False):
        first, *rest = lines
        self.session.add_line(first if quiet else f"[Debugger] {first}")
        for line in rest:
            self.session.add_line(line)

    # Going on

    def pause(self):
        self.asked_to_pause = True
        self.session.execute("stop")

    def go_on(self):
        """Cores that are at a breakpoint do one step first. An interrupt
        could lead back to it otherwise"""
        self.expected_hit = False
        self.steps_left = 0
        self.to_skip = []
        wanted = {a for n, places in self.places.items()
                  if self.kind_of(n) == "x" for a, _ in places}
        left = list(range(self.cores)) if wanted else []

        def look(_=None):
            if not left:
                self.skip_next()
                return
            core = left.pop(0)

            def got(values, _):
                if values.get("PC") in wanted:
                    self.to_skip.append(core)
                look()

            memory.read_registers(self.session, core, got)

        look()

    def skip_next(self):
        if self.asked_to_pause:
            self.purpose = ""
            self.check([], [], "")
        elif self.to_skip:
            self.single_step(self.to_skip.pop(0), "skip")
        else:
            self.purpose = ""
            self.context_left()
            self.session.execute("cont")

    def context_left(self):
        was_paused = self.paused
        self.context = None
        if was_paused:
            self.resumed.emit()

    def single_step(self, core, purpose):
        def answered(_, error):
            if error:
                self.late.stop()
                self.purpose = ""
                self.say(f"Not possible: {error}")

        self.purpose = purpose
        self.late.start()
        self.session.execute("qom-set", answered, path=self.board["path"],
                             property="step", value=core)

    def need_pause_only(self):
        if not self.paused:
            raise Problem("The IHU has to be paused for this")

    def need_pause(self):
        self.need_pause_only()
        if self.context.core < 0:
            raise Problem("Choose a core first. This thread has none")

    def choose_frame(self, number):
        self.frame = number
        self.stopped.emit()

    def choose_core(self, core):
        if not 0 <= core < self.cores:
            raise Problem(f"There is no core {core}")

        def found(context):
            self.run(self.trace(context), lambda _: self.settle(
                context, [f"{capital(context.title)}",
                          *self.frame_lines(context)], True),
                     context.process, core)

        self.look(core, found)

    def show_code(self, address, data, process):
        """[(what symbols.show_code() gives, name of the function)]. A
        generator, see run()"""
        for i, word in enumerate(arm.words_of(data)):
            target = arm.branch_target(word, address + i * 4)
            if target is not None:
                yield from self.learn(target, process)
        rows = []
        for row in symbols.show_code(
                data, address, lambda a: self.describe(a, process)):
            yield from self.learn(row[0], process)
            rows.append((row, self.describe(row[0], process).partition(
                " + ")[0]))
        return rows

    def step(self, count=1):
        """One instruction of the core that is shown"""
        self.need_pause()
        self.steps_left = max(1, count)
        self.single_step(self.context.core, "step")

    def step_over(self):
        """The same, but a call is done as a whole"""
        self.need_pause()
        context = self.context
        pc = context.regs[arm.PC] & ~3

        def decided(data):
            if data and arm.is_call(arm.words_of(data)[0]):
                self.run_to(pc + 4, context.regs[arm.SP])
            else:
                self.step()

        def work():
            return (yield pc, 4)

        self.run(work(), decided, context.process, context.core)

    def step_out(self):
        """Until the function that is chosen has returned"""
        self.need_pause()
        frames = self.context.frames
        if self.frame + 1 >= len(frames):
            raise Problem("It is not known where this returns to")
        caller = frames[self.frame + 1]
        self.run_to(caller.pc, caller.sp, caller.process)

    def run_to(self, address, sp=0, process=None):
        """Until this thread is there. sp tells apart calls of the same
        function by itself"""
        self.need_pause()
        process = process or self.context.process
        self.temporary = {
            "address": address, "sp": sp, "thread": self.context.thread,
            "table": process.table if process and address < ce.KERNEL else 0}
        self.send()
        self.go_on()

    # Breakpoints. Those in a module are kept as its name and an offset, so that
    # they are right in other runs, too

    def resolve(self, found):
        """[(address, page table or 0)] of where one is now"""
        programs = [p for p in self.windows.processes
                    if p.name.lower() == found["process"].lower()]
        tables = [p.table for p in programs if p.table is not None]
        if "module" not in found:
            address = found["address"]
            return [(address, t) for t in
                    (tables if found["process"] else [0])]
        name, places = found["module"].lower(), []
        for process in programs or self.windows.processes:
            if process.table is None:
                continue
            for module in [process.program] * (not process.kernel) + \
                    process.modules:
                if module.name.lower() != name:
                    continue
                address = module.base + found["offset"]
                own = module.name == process.name and not process.kernel
                if found["process"] or own:
                    if not process.kernel:
                        places.append((address, process.table))
                    else:
                        places += [(address, t) for t in tables]
                else:
                    places.append((address, 0))
        return sorted(set(places))

    def send(self):
        """Tell QEMU, if there is something new"""
        if not self.board or self.missing or not self.session.qmp_ready:
            return
        before = self.places
        self.places = {b["number"]: self.resolve(b)
                       for b in self.breakpoints if b["on"]}
        lines = [f"{b['number']} {b['kind']} {address:x} {b['size']} {t:x}"
                 for b in self.breakpoints if b["on"]
                 for address, t in self.places[b["number"]]]
        if t := self.temporary:
            lines.append(f"0 x {t['address']:x} 1 {t['table'] or 0:x}")
        text = "\n".join(lines)
        if text != self.sent and (text or self.sent):
            def answered(_, error):
                if error:
                    self.missing = "not found" in error or \
                        "nvalid object path" in error
                    self.sent = None
                    self.say("This QEMU build has no breakpoints yet. Run "
                             "scripts/build.sh and start the IHU again"
                             if self.missing else f"Not possible: {error}")

            self.sent = text
            self.session.execute("qom-set", answered, path=self.board["path"],
                                 property="breakpoints", value=text)
        if before != self.places:
            self.changed.emit()

    def add(self, address=None, process=None, kind="x", size=4, module=None,
            offset=0, only=False, **more):
        """only: for this program alone. A place is an address, or an offset in
        a module that may not be there yet"""
        if address is not None:
            if kind == "x" and address & 3:
                raise Problem("ARM code is at multiples of 4")
            found = self.windows.find(address, process)
            if found:
                module, offset = found.name, address - found.base
        entry = {"number": max([b["number"] for b in self.breakpoints],
                               default=0) + 1,
                 "kind": kind, "size": 1 if kind == "x" else size,
                 "process": process.name if only and process else "",
                 "on": True, **more}
        if module:
            entry.update(module=module, offset=offset)
            entry["label"] = self.describe(address, process) \
                if address is not None else f"{module} + {offset:X}"
        else:
            entry.update(address=address, label=f"{address:08X}")
            if not entry["process"] and address < ce.KERNEL and process:
                # Without a module, it only means something in one program
                entry["process"] = process.name
        self.breakpoints.append(entry)
        self.save()
        return entry

    def at(self, address, process):
        """The breakpoint for code at an address, or None"""
        table = process.table if process and address < ce.KERNEL else 0
        return next((self.numbered(n) for n, places in self.places.items()
                     if self.kind_of(n) == "x" and
                     any(a == address and t in (0, table)
                         for a, t in places)), None)

    def toggle(self, address, process):
        found = self.at(address, process)
        if found:
            self.remove(found)
            return
        self.add(address, process)

    def remove(self, *entries):
        for entry in entries:
            self.breakpoints.remove(entry)
        self.save()

    def switch(self, entry, on):
        entry["on"] = on
        self.save()

    def save(self):
        self.send()
        self.session.save_machine()
        self.changed.emit()

    def own_names(self, module):
        return self.session.machine.symbols.setdefault(
            module.name.lower(), {})

    def set_name(self, module, offset, name):
        names = self.own_names(module).setdefault("names", {})
        if name:
            names[f"{offset:X}"] = name
        else:
            names.pop(f"{offset:X}", None)
        self.names_changed(module)

    def set_file(self, module, path):
        """Returns what came of it"""
        own = self.own_names(module)
        if path:
            own["file"] = path
        else:
            own.pop("file", None)
        problem = self.names_changed(module)
        if problem:
            own.pop("file", None)
            return f"Not read: {problem}"
        try:
            count = len(symbols.read_file(path, module.base)) if path else 0
        except (OSError, ValueError) as error:
            own.pop("file", None)
            return f"Not read: {error}"
        return f"{module.name}: {count} names from the file"

    def names_changed(self, module):
        table = self.symbols.table(module)
        problem = table and self.symbols.add_own(table)
        self.session.save_machine()
        if self.paused:
            self.stopped.emit()
        return problem

    def waiting(self, entry):
        """Whether its program or module is not there yet"""
        return self.session.active and entry["on"] and \
            not self.places.get(entry["number"])

    # Values such as [r0 + 8] == 1

    TOKENS = re.compile(
        r"\s*(?:(?P<text>\"[^\"]*\")|(?P<module>[\w.\-]+\.(?:exe|dll|cpl)\b"
        r"(?:!(?:\"[^\"]*\"|[\w:.?@$~]+))?)"
        r"|(?P<number>0[xX][0-9a-fA-F]+|0n\d+)"
        r"|(?P<sized>[bh]\[)|(?P<name>[A-Za-z_?@$0-9][\w:.?@$!]*)"
        r"|(?P<sign>&&|\|\||==|!=|<=|>=|<<|>>|[-+*&|^~!()<>\[\]]))",
        re.IGNORECASE)
    LEVELS = [["||"], ["&&"], ["|"], ["^"], ["&"], ["==", "!="],
              ["<", ">", "<=", ">="], ["<<", ">>"], ["+", "-"], ["*"]]
    DO = {"||": lambda a, b: int(bool(a or b)),
          "&&": lambda a, b: int(bool(a and b)),
          "|": lambda a, b: a | b, "^": lambda a, b: a ^ b,
          "&": lambda a, b: a & b, "==": lambda a, b: int(a == b),
          "!=": lambda a, b: int(a != b), "<": lambda a, b: int(a < b),
          ">": lambda a, b: int(a > b), "<=": lambda a, b: int(a <= b),
          ">=": lambda a, b: int(a >= b), "<<": lambda a, b: a << (b & 31),
          ">>": lambda a, b: a >> (b & 31), "+": lambda a, b: a + b,
          "-": lambda a, b: a - b, "*": lambda a, b: a * b}

    def tokens(self, text):
        found, place = [], 0
        text = text.rstrip()
        while place < len(text):
            match = self.TOKENS.match(text, place)
            if not match:
                raise Problem(f"Not understood: {text[place:].strip()}")
            found.append((match.lastgroup, match[match.lastgroup]))
            place = match.end()
        return found

    def evaluate(self, text, context=None, process=None):
        """The value of an expression, as 32 bits without a sign. Numbers are
        hexadecimal. A generator, see run()"""
        rest = self.tokens(text)
        process = process or context and context.process

        def take(*signs):
            if rest and rest[0][0] == "sign" and rest[0][1] in signs:
                return rest.pop(0)[1]
            return None

        def need(sign):
            if not take(sign):
                raise Problem(f"“{sign}” is missing")

        def level(i):
            if i == len(self.LEVELS):
                return (yield from single())
            value = yield from level(i + 1)
            while sign := take(*self.LEVELS[i]):
                value = self.DO[sign](value, (yield from level(i + 1))) & \
                    arm.WORD
            return value

        def single():
            if not rest:
                raise Problem("Something is missing at the end")
            if sign := take("-", "~", "!", "("):
                if sign == "(":
                    value = yield from level(0)
                    need(")")
                    return value
                value = yield from single()
                return {"-": -value, "~": ~value, "!": not value}[sign] & \
                    arm.WORD
            kind, token = rest.pop(0)
            if token.lower() in ("[", "b[", "h["):
                address = yield from level(0)
                need("]")
                size = {"b": 1, "h": 2}.get(token[0].lower(), 4)
                data = yield address, size
                if not data:
                    raise Problem(f"Nothing can be read at {address:08X}")
                return int.from_bytes(data, "little")
            if kind == "sign":
                raise Problem(f"Not expected here: {token}")
            if kind == "number":
                return (int(token[2:]) if token[1].lower() == "n" else
                        int(token, 16)) & arm.WORD
            return (yield from self.value_of(token.replace('"', ""), context,
                                             process))

        value = yield from level(0)
        if rest:
            raise Problem(f"Not expected here: {rest[0][1]}")
        return value

    def value_of(self, name, context, process):
        """A register, a number, a module or something with a name"""
        lower = name.lower()
        names = [f"r{i}" for i in range(13)] + ["sp", "lr", "pc"]
        if lower in names or lower == "psr":
            if not context:
                raise Problem("Registers can only be used while it is paused")
            regs = context.frames[self.frame].regs if context.frames and \
                context is self.context else context.regs
            return context.psr if lower == "psr" else regs[names.index(lower)]
        if re.fullmatch(r"[0-9a-fA-F]{1,8}", name):
            return int(name, 16)
        module, _, wanted = name.rpartition("!")
        modules = self.modules(process)
        if not module:
            for found in modules:
                if lower in (found.name.lower(),
                             found.name.lower().rpartition(".")[0]):
                    return found.base
        else:
            modules = [m for m in modules if module.lower() in (
                m.name.lower(), m.name.lower().rpartition(".")[0])]
            if not modules:
                raise Problem(f"There is no module {module}")
        for found in modules:
            yield from self.symbols.load(found)
            places = self.symbols.find(found, wanted)
            if not places and wanted.lower().startswith("sub_"):
                return int(wanted[4:], 16)
            if len(places) > 1:
                raise Problem(f"{wanted} is at several places: " + ", ".join(
                    f"{p:08X}" for p in places[:12]))
            if places:
                return places[0]
        raise Problem(f"There is nothing with the name {name}")

    def modules(self, process):
        """What a program can see, itself first. Without one, the libraries of
        all programs, which are at the same addresses in each"""
        kernel = self.windows.kernel
        if process and not process.kernel:
            own = [process.program] + process.modules
        else:
            own = list({symbols.Symbols.key(m): m
                        for p in self.windows.processes if not p.kernel
                        for m in p.modules}.values())
        return own + (kernel.modules if kernel else [])


def capital(text):
    return text[:1].upper() + text[1:]
