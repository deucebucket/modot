"""The little language for `play` and `film`: "hold right 1s, click Shop/Buy, drag Card to Slot"."""

import re

from .platform import ModotError

TICKS = 60
TAP = 3  # ticks
NAMED = r'(?:"[^"]+"|\S+)'
PLACE = rf"(?:-?[\d.]+ -?[\d.]+|{NAMED})"
TIME = r"\d+(?:\.\d+)?(?:ms|s|m)"
MOVES = [
    ("wait", rf"wait (?P<time>{TIME}|[\d.]+)"),
    ("hold", rf"hold (?P<what>\S+) (?P<time>{TIME}|[\d.]+)"),
    ("tap", r"tap (?P<what>\S+)"),
    ("tap", r"key (?P<key>\S+)"),
    ("type", r'type "(?P<text>[^"]*)"'),
    ("click", rf"(?P<verb>click|double)(?: (?P<button>left|right|middle)(?= ))? (?P<at>{PLACE})"),
    ("point", rf"point (?P<at>{PLACE})"),
    ("drag", rf"(?P<verb>drag|swipe) (?P<start>{PLACE}) to (?P<at>{PLACE})(?: (?P<time>{TIME}))?"),
    ("touch", rf"touch (?P<at>{PLACE})(?: (?P<time>{TIME}))?"),
    ("scroll", rf"scroll (?P<way>up|down|left|right)(?: (?P<count>\d+))?(?: on (?P<at>{PLACE}))?"),
    ("tap", r"(?P<what>\S+)"),
]
EXAMPLES = ["hold right 2s", "hold right@0.5+up 1s", "tap jump", "wait 1s", "click Shop/Buy", "click right 400 300", "double Item",
            "point 400 300", "drag Card to Slot 0.5s", "scroll down 3 on List", "key Ctrl+S", "hold key:W 1s", 'type "hello"',
            "touch 100 200", "swipe 100 200 to 300 200"]


def seconds(text):
    match = re.fullmatch(r"(\d+(?:\.\d+)?)(ms|s|m)?", text.strip())
    if not match:
        raise ModotError(f"Can't read the time '{text}'. Use 500ms, 2s or 3m.")
    return float(match[1]) * {"ms": 0.001, "s": 1, "m": 60, None: 1}[match[2]]


def ticks_in(text, otherwise=None):
    return max(round(seconds(text) * TICKS), 1) if text else otherwise


def place(text):
    """Pixels as [x, y], or the name of something on screen."""
    if re.fullmatch(r"-?[\d.]+ -?[\d.]+", text):
        return [float(n) for n in text.split()]
    return text.strip('"')


def parse_moves(text):
    """'hold right+up 2s, tap jump, wait 1s' -> (input events, total ticks)."""
    events, tick = [], 0

    def press(what, length):
        # "+" joins actions, but in "key:Ctrl+S" it belongs to the key.
        for one in [what] if what.startswith("key:") else what.split("+"):
            name, _, strength = one.partition("@")
            if strength and not re.fullmatch(r"0?\.\d+|1|1\.0|0\.\d+", strength):
                raise ModotError(f"Can't press '{one}'. Strength goes from 0 to 1, as in right@0.5.")
            events.append({"tick": tick, "action": name, "down": True, "strength": float(strength or 1)})
            events.append({"tick": tick + length, "action": name, "down": False})

    for step in filter(None, (s.strip() for s in re.findall(r'(?:"[^"]*"|[^,"])+', text))):
        for kind, pattern in MOVES:
            match = re.fullmatch(pattern, step)
            if match:
                break
        else:
            raise ModotError(f"Can't read '{step}'.", examples=EXAMPLES)
        part = match.groupdict()
        at = place(part["at"]) if part.get("at") else None
        if kind == "wait":
            tick += round(seconds(part["time"]) * TICKS)
        elif kind == "hold":
            length = ticks_in(part["time"])
            press(part["what"], length)
            tick += length
        elif kind == "tap":
            press(f"key:{part['key']}" if part.get("key") else part["what"], TAP)
            tick += TAP + 1
        elif kind == "type":
            for i, letter in enumerate(part["text"]):
                events.append({"tick": tick + i, "text": letter})
            tick += len(part["text"]) + 1
        elif kind == "click":
            button = f"mouse:{part['button'] or 'left'}"
            events.append({"tick": tick, "at": at})
            tick += 1  # hovering first, as a hand would
            press(button, TAP)
            tick += TAP + 1
            if part["verb"] == "double":
                press(button + "*2", TAP)
                tick += TAP + 1
        elif kind == "point":
            events.append({"tick": tick, "at": at})
            tick += 1
        elif kind == "drag":
            start, length = place(part["start"]), ticks_in(part["time"], 20)
            finger = part["verb"] == "swipe"
            events.append({"tick": tick, "at": start, **({"touch": "down"} if finger else {})})
            if not finger:
                tick += 1
                events.append({"tick": tick, "action": "mouse:left", "down": True})
            for i in range(1, length + 1):
                events.append({"tick": tick + i, "at": at, "from": start, "part": i / length, **({"touch": "move"} if finger else {})})
            tick += length + 1
            events.append({"tick": tick, "at": at, "touch": "up"} if finger else {"tick": tick, "action": "mouse:left", "down": False})
            tick += 1
        elif kind == "touch":
            length = ticks_in(part["time"], TAP)
            events.append({"tick": tick, "at": at, "touch": "down"})
            events.append({"tick": tick + length, "at": at, "touch": "up"})
            tick += length + 1
        elif kind == "scroll":
            if at is not None:
                events.append({"tick": tick, "at": at})
                tick += 1
            for i in range(int(part["count"] or 1)):
                events.append({"tick": tick + i, "scroll": part["way"]})
            tick += int(part["count"] or 1)
    return events, tick
