"""`modot debug`: Godot's own console debugger, worked by modot instead of typed into."""

import re
import threading
from pathlib import Path

from .platform import ModotError

PROMPT = b"debug> "
# How Godot's debugger begins a stop. Only this counts: a game can print "debug> " too.
STOPPED = re.compile(r"Debugger Break, Reason: '(.*)'\r?\n\*Frame \d+ - .*\r?\nEnter \"help\" for assistance\.\r?\n$")


class Debugger:
    """Reads what the game prints. When it stops, notes where it is and what everything holds, and lets it go on."""

    def __init__(self, stops, watch=(), members=False):
        self.stops, self.most, self.watch, self.members = [], stops, list(watch), members
        self.output = []
        self.thread = self.process = self.log = None

    def attach(self, process, log):
        self.process, self.log = process, log
        self.thread = threading.Thread(target=self._listen, daemon=True)
        self.thread.start()

    def close(self):
        """Waits for the game to end and for the last of its output, such as the profiler's summary."""
        if self.thread is None:
            return
        self.thread.join(timeout=30)
        for pipe in (self.process.stdin, self.process.stdout):
            try:
                pipe.close()
            except OSError:
                pass
        try:
            self.process.wait(timeout=30)
        except Exception:  # still there after all: make sure it doesn't outlive modot
            self.process.kill()
            self.process.wait()
        self.log.close()

    def _read(self, stop_only):
        """Everything printed until the next prompt, or None at the end. With `stop_only`, only a prompt that
        begins a stop counts."""
        text = b""
        while True:
            byte = self.process.stdout.read(1)
            if not byte:
                self.output.append(text.decode(errors="replace"))
                return None
            self.log.write(byte)
            if byte == b"\n":
                self.log.flush()
            text += byte
            if text.endswith(PROMPT):
                said = text[:-len(PROMPT)].decode(errors="replace")
                if not stop_only or STOPPED.search(said):
                    return said.replace("\r\n", "\n")

    def _ask(self, line):
        self.process.stdin.write(line.encode() + b"\n")
        self.process.stdin.flush()
        return (self._read(False) or "").strip("\n")

    def _listen(self):
        try:
            while (text := self._read(True)) is not None:
                self.output.append(text)
                if len(self.stops) >= self.most:
                    self.process.kill()
                    continue
                reason = STOPPED.search(text)
                frames = re.findall(r"Frame \d+ - (.*?):(\d+) in function '(.*?)'", self._ask("bt"))
                stop = {"at": f"{frames[0][0]}:{frames[0][1]}" if frames else "?", "why": reason[1] if reason else "?",
                        "called_by": [f"{f}:{line} {name}" for f, line, name in frames[:12]
                                      if not f.endswith("modot/harness.gd")],
                        "locals": self._values(self._ask("lv"))}
                if self.members:
                    stop["members"] = self._values(self._ask("mv"))
                if self.watch:
                    stop["watch"] = {w: self._ask(f"p {w}") for w in self.watch}
                self.stops.append(stop)
                if len(self.stops) >= self.most:
                    self.process.kill()
                else:
                    self.process.stdin.write(b"c\n")
                    self.process.stdin.flush()
        except (OSError, ValueError):
            pass  # the game closed

    @staticmethod
    def _values(text):
        found, name = {}, None
        for line in text.split("\n"):
            match = re.match(r"(@?\w+): ?(.*)", line)
            if match:
                name = match[1]
                found[name] = match[2][:300]
            elif name and len(found[name]) < 300:
                found[name] += "\n" + line
        return found


def breakpoints(project, places):
    """'player.gd:12', './player.gd:12', 'res://player.gd:12' or a full path -> res://player.gd:12, as Godot
    compares them."""
    made = []
    root = Path(project).resolve()
    for place in places:
        file, _, line = place.rpartition(":")
        if not file or not line.isdigit():
            raise ModotError(f"Can't stop at '{place}'. Give a script and a line, such as player.gd:12.")
        if file.startswith("res://"):
            candidates = [root / file.removeprefix("res://")]
        else:
            candidates = [Path(file)] if Path(file).is_absolute() else [root / file, Path.cwd() / file]
        path = next((c.resolve() for c in candidates if c.is_file()), None)
        if path is None or not path.is_relative_to(root):
            raise ModotError(f"Can't stop at '{place}': there is no such script in the project {root}.")
        lines = path.read_text(encoding="utf-8").split("\n")
        if int(line) < 1 or int(line) > len(lines) or not lines[int(line) - 1].strip() \
                or lines[int(line) - 1].strip().startswith("#"):
            raise ModotError(f"{place} has no code on it, so the game would never stop there.")
        made.append(f"res://{path.relative_to(root).as_posix()}:{line}".replace(" ", "%20"))
    return made


def slowest(output, ticks, count):
    """Reads the summary Godot's script profiler prints as the game ends: which functions took the time."""
    text = "".join(output).replace("\r\n", "\n")
    part = text[text.rfind("ACCUMULATED: total:"):]
    found = []
    for name, total, own, calls in re.findall(
            r"^\d+:(.*)\n\ttotal: ([\d.e+-]+)/-?\d+ % \tself: ([\d.e+-]+)/-?\d+ % tcalls: (\d+)", part, re.M):
        if int(calls) == 0 or re.search(r"modot/(harness|eye)\.gd", name):
            continue
        file, line, function = (name.split("::") + ["", ""])[:3]
        found.append({"function": f"{file}:{line} {function}" if function else name, "calls": int(calls),
                      "own_ms": round(float(own) * 1000, 2), "total_ms": round(float(total) * 1000, 2),
                      "own_ms_per_tick": round(float(own) * 1000 / max(ticks, 1), 4)})
    return sorted(found, key=lambda f: -f["own_ms"])[:count]
