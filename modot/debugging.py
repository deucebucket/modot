"""`modot debug` and `profile`: Godot's own console debugger, worked by modot instead of typed into."""

import re
import threading

from .platform import ModotError

PROMPT = "debug> "


class Debugger:
    """Reads what the game prints. When it stops, notes where it is and what everything holds, and lets it go on."""

    def __init__(self, stops, watch, members):
        self.stops, self.most, self.watch, self.members = [], stops, watch, members
        self.output = []

    def attach(self, process, log):
        self.process, self.log = process, log
        self.thread = threading.Thread(target=self._listen, daemon=True)
        self.thread.start()

    def close(self):
        """Waits for the last of the output, which the profiler writes at the end."""
        self.thread.join(timeout=10)
        self.log.close()
        for pipe in (self.process.stdin, self.process.stdout):
            try:
                pipe.close()
            except OSError:
                pass

    def _read(self):
        """Everything printed until the next prompt, or None at the end."""
        text = b""
        while not text.endswith(PROMPT.encode()):
            byte = self.process.stdout.read(1)
            if not byte:
                self.output.append(text.decode(errors="replace"))
                return None
            self.log.write(byte)
            if byte == b"\n":
                self.log.flush()
            text += byte
        return text[:-len(PROMPT)].decode(errors="replace").replace("\r\n", "\n")

    def _ask(self, line):
        self.process.stdin.write(line.encode() + b"\n")
        self.process.stdin.flush()
        return (self._read() or "").strip("\n")

    def _listen(self):
        try:
            while (text := self._read()) is not None:
                self.output.append(text)
                if len(self.stops) >= self.most:
                    self.process.kill()
                    continue
                reason = re.findall(r"Debugger Break, Reason: '(.*)'", text)
                frames = re.findall(r"Frame \d+ - (.*?):(\d+) in function '(.*?)'", self._ask("bt"))
                stop = {"at": f"{frames[0][0]}:{frames[0][1]}" if frames else "?", "why": reason[-1] if reason else "?",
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
    made = []
    for place in places:
        file, _, line = place.rpartition(":")
        file = file.removeprefix("res://")
        if not line.isdigit() or not (project / file).is_file():
            raise ModotError(f"Can't stop at '{place}'. Give a script and a line, such as player.gd:12.")
        lines = (project / file).read_text(encoding="utf-8").split("\n")
        if int(line) > len(lines) or not lines[int(line) - 1].strip() or lines[int(line) - 1].strip().startswith("#"):
            raise ModotError(f"{place} has no code on it, so the game would never stop there.")
        made.append(f"res://{file}:{line}".replace(" ", "%20"))
    return made


def slowest(output, ticks, count):
    """Reads the profiler's summary: which functions took the time."""
    text = "".join(output)
    part = text[text.rfind("ACCUMULATED: total:"):]
    found = []
    for name, total, own, calls in re.findall(
            r"^\d+:(.*)\n\ttotal: ([\d.e+-]+)/-?\d+ % \tself: ([\d.e+-]+)/-?\d+ % tcalls: (\d+)", part, re.M):
        if "modot/" in name and ("harness.gd" in name or "eye.gd" in name):
            continue
        file, line, function = (name.split("::") + ["", ""])[:3]
        found.append({"function": f"{file}:{line} {function}" if function else name, "calls": int(calls),
                      "own_ms": round(float(own) * 1000, 2), "total_ms": round(float(total) * 1000, 2),
                      "own_ms_per_tick": round(float(own) * 1000 / max(ticks, 1), 4)})
    return sorted(found, key=lambda f: -f["own_ms"])[:count]

