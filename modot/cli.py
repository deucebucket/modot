"""The modot command line. Every command prints one JSON object and exits 0 on success."""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import __version__, trial
from . import exporting, filing, make, web
from .doc import doc
from .debugging import Debugger, breakpoints, slowest
from .package import SYSTEMS, build, this_system
from .platform import ModotError, drawing_mode, engine_folder, eval_asked, find_godot, picture_folder
from .ready import NEEDS_SCULTA, convert_models, import_new, import_now, needs_trust, refuse_broken
from .session import Session, Stuck, check, find_project, read_errors
from .tests_of_game import run_tests

TICKS = 60
TAP = 3  # ticks
DEFAULT_BOT = "res://modot/bot.gd"


def seconds(text):
    match = re.fullmatch(r"(\d+(?:\.\d+)?)(ms|s|m)?", text.strip())
    if not match:
        raise ModotError(f"Can't read the time '{text}'. Use 500ms, 2s or 3m.")
    return float(match[1]) * {"ms": 0.001, "s": 1, "m": 60, None: 1}[match[2]]


BUTTONS = ("left", "right", "middle")
WHEEL = {"up": "wheel_up", "down": "wheel_down", "left": "wheel_left", "right": "wheel_right"}
MODIFIERS = ("shift", "ctrl", "control", "alt", "option", "meta", "cmd", "command", "windows", "super")
MOVES_HELP = ("Use: hold right 2s, hold right@0.5 1s, tap jump, wait 1s, hold key:w 1s, key ctrl+s, tap mouse:left, "
              "turn 200 -50 1s, point 300 200, click 300 200, drag 100 100 to 300 200 1s, scroll down 3, type \"hello\", "
              "touch 300 200, swipe 100 100 to 300 100 0.5s")


def _steps(text):
    """Splits moves on commas, except inside quotes, where typed text may have them."""
    steps, step, quoted = [], "", False
    for char in text:
        if char == '"':
            quoted = not quoted
        if char == "," and not quoted:
            steps.append(step)
            step = ""
        else:
            step += char
    if quoted:
        raise ModotError(f"A quote is not closed in '{text}'.")
    return [s.strip() for s in steps + [step] if s.strip()]


def _numbers(words, count, step):
    try:
        values = [float(w) for w in words]
    except ValueError:
        values = []
    if len(values) != count:
        raise ModotError(f"Can't read '{step}'. {MOVES_HELP}")
    return values


def _inputs(text):
    """'right+key:ctrl+s' -> ['right', 'key:ctrl+s']: a + after a modifier key joins the next key to it."""
    found = []
    for part in text.split("+"):
        if found and ":" not in part and found[-1].startswith("key:") \
                and found[-1].rpartition("+")[2].removeprefix("key:").lower() in MODIFIERS:
            found[-1] += "+" + part
        else:
            found.append(part)
    return found


def _press(name, tick, length):
    """One input held from `tick` for `length` ticks: an action, maybe at a strength (right@0.5), key:NAME or
    mouse:BUTTON."""
    kind, _, which = name.partition(":")
    strength = None
    if not which and "@" in name:
        name, _, given = name.partition("@")
        try:
            strength = float(given)
        except ValueError:
            strength = -1
        if not 0 < strength <= 1:
            raise ModotError(f"Can't read the strength in '{name}@{given}'. It goes above 0 up to 1, as in right@0.5.")
    if kind == "key" and which and "@" not in which:
        held = {"key": which}
    elif kind == "mouse" and which in (*BUTTONS, *WHEEL.values()):
        held = {"button": which}
    elif not which and name:
        held = {"action": name}
    else:
        raise ModotError(f"Can't read the input '{name}'. Use an action name, key:w, key:space, key:ctrl+s, "
                         f"or mouse:left, mouse:right, mouse:middle.")
    down = {"tick": tick, **held, "down": True}
    if strength is not None:
        down["strength"] = strength
    return [down, {"tick": tick + length, **held, "down": False}]


def parse_moves(text):
    """'hold right+up 2s, tap jump, wait 1s' -> (input events, total ticks)."""
    events, tick = [], 0
    for step in _steps(text):
        verb, *rest = step.split()
        if verb == "wait" and len(rest) == 1:
            tick += round(seconds(rest[0]) * TICKS)
            continue
        if verb == "type":
            typed = step[len("type"):].strip()
            if len(typed) < 3 or typed[0] != '"' or typed[-1] != '"':
                raise ModotError(f"Can't read '{step}'. Put the text in quotes: type \"hello\"")
            for char in typed[1:-1]:
                events.append({"tick": tick, "text": char})
                tick += 1
            continue
        if verb in ("turn", "point", "click", "drag", "scroll"):
            tick = _pointer_step(verb, rest, step, tick, events)
            continue
        if verb in ("touch", "swipe"):
            tick = _finger_step(verb, rest, step, tick, events)
            continue
        if verb == "hold" and len(rest) == 2:
            length = max(round(seconds(rest[1]) * TICKS), 1)
        elif verb == "tap" and len(rest) == 1:
            length = TAP
        elif verb == "key" and len(rest) == 1:
            verb, rest, length = "tap", [f"key:{rest[0]}"], TAP
        elif len(step.split()) == 1:  # a bare action is a tap
            rest, length = [verb], TAP
        else:
            raise ModotError(f"Can't read '{step}'. {MOVES_HELP}")
        for name in _inputs(rest[0]):
            events += _press(name, tick, length)
        tick += length + (1 if verb != "hold" else 0)
    return events, tick


def _spread(dx, dy, ticks, tick, events):
    """A movement of the mouse, shared evenly over `ticks`, as a hand would move it."""
    for i in range(ticks):
        events.append({"tick": tick + i, "move": [dx / ticks, dy / ticks]})


def _place(words, step):
    """X Y in pixels, or the name of a node, whose middle the game works out."""
    return words[0] if len(words) == 1 else _numbers(words, 2, step)


def _pointer_step(verb, rest, step, tick, events):
    """Mouse moves, which work in the same pixels as `look`. Returns the tick after them."""
    if verb == "turn":  # relative, as mouse look reads it
        if len(rest) not in (2, 3):
            raise ModotError(f"Can't read '{step}'. Use: turn 200 -50, or turn 200 -50 1s")
        dx, dy = _numbers(rest[:2], 2, step)
        ticks = max(round(seconds(rest[2]) * TICKS), 1) if len(rest) == 3 else 1
        _spread(dx, dy, ticks, tick, events)
        return tick + ticks
    if verb == "point":
        events.append({"tick": tick, "point": _place(rest, step)})
        return tick + 1
    if verb == "click":
        button = rest.pop(0) if len(rest) in (2, 3) and rest[0] in BUTTONS else "left"
        if rest:
            events.append({"tick": tick, "point": _place(rest, step)})
            tick += 1
        events.extend(_press(f"mouse:{button}", tick, 1))
        return tick + 2
    if verb == "drag":
        if len(rest) not in (5, 6) or rest[2] != "to":
            raise ModotError(f"Can't read '{step}'. Use: drag 100 100 to 300 200, or drag 100 100 to 300 200 1s")
        start, end = _numbers(rest[:2], 2, step), _numbers(rest[3:5], 2, step)
        ticks = max(round(seconds(rest[5]) * TICKS), 1) if len(rest) == 6 else 10
        events.append({"tick": tick, "point": start})
        events.append({"tick": tick + 1, "button": "left", "down": True})
        _spread(end[0] - start[0], end[1] - start[1], ticks, tick + 2, events)
        events.append({"tick": tick + 2 + ticks, "button": "left", "down": False})
        return tick + 3 + ticks
    # scroll
    if not rest or rest[0] not in WHEEL or len(rest) > 2:
        raise ModotError(f"Can't read '{step}'. Use: scroll down, or scroll up 3")
    for _ in range(int(_numbers(rest[1:], 1, step)[0]) if len(rest) == 2 else 1):
        events.extend(_press(f"mouse:{WHEEL[rest[0]]}", tick, 1))
        tick += 2
    return tick


def _finger_step(verb, rest, step, tick, events):
    """A finger on a touch screen, in the same pixels as `look`. Returns the tick after it."""
    if verb == "touch":  # touch 300 200, touch Start, either with a time to keep the finger there
        timed = len(rest) in (2, 3) and re.fullmatch(r"\d+(\.\d+)?(ms|s|m)", rest[-1])
        length = max(round(seconds(rest[-1]) * TICKS), 1) if timed else TAP
        place = rest[:-1] if timed else rest
        if len(place) not in (1, 2):
            raise ModotError(f"Can't read '{step}'. Use: touch 300 200, touch Start, or touch 300 200 1s")
        events.append({"tick": tick, "touch": True, "down": True, "point": _place(place, step)})
        events.append({"tick": tick + length, "touch": True, "down": False})
        return tick + length + 1
    if len(rest) not in (5, 6) or rest[2] != "to":
        raise ModotError(f"Can't read '{step}'. Use: swipe 100 100 to 300 100, or swipe 100 100 to 300 100 0.5s")
    start, end = _numbers(rest[:2], 2, step), _numbers(rest[3:5], 2, step)
    ticks = max(round(seconds(rest[5]) * TICKS), 1) if len(rest) == 6 else 10
    events.append({"tick": tick, "touch": True, "down": True, "point": start})
    for i in range(ticks):
        events.append({"tick": tick + 1 + i, "touch": True, "move": [(end[0] - start[0]) / ticks, (end[1] - start[1]) / ticks]})
    events.append({"tick": tick + 1 + ticks, "touch": True, "down": False})
    return tick + 2 + ticks


def differences(before, after, path=""):
    """What changed between two states, as {path: [old, new]}."""
    if isinstance(before, dict) and isinstance(after, dict):
        out = {}
        for key in after:
            here = f"{path}.{key}" if path else str(key)
            if key in before:
                out.update(differences(before[key], after[key], here))
            else:
                out[here] = [None, after[key]]
        return out
    if isinstance(before, list) and isinstance(after, list) and len(before) <= len(after):
        out = {}
        for i, pair in enumerate(zip(before, after)):
            out.update(differences(*pair, f"{path}[{i}]"))
        for i in range(len(before), len(after)):
            out[f"{path}[{i}]"] = [None, after[i]]
        return out
    return {} if before == after else {path: [before, after]}


def shorten(result):
    """Lists many things of one kind once, and leaves out what a zoomed picture doesn't show."""
    crop, groups = result.get("crop"), {}
    for item in result["seen"]:
        x, y, w, h = item["rect"]
        if crop and not (x < crop[0] + crop[2] and x + w > crop[0] and y < crop[1] + crop[3] and y + h > crop[1]):
            continue
        same = tuple((k, v) for k, v in item.items() if k != "rect")
        groups.setdefault(same, []).append(item["rect"])
    seen = []
    for same, rects in groups.items():
        if len(rects) > 2:
            seen.append({**dict(same), "count": len(rects), "rects": rects})
        else:
            seen += [{**dict(same), "rect": rect} for rect in rects]
    return {**result, "seen": seen}


def camera(place, aim):
    """`look --from x,y,z --at x,y,z|node` as the game reads it: where a 3D camera goes for one picture."""
    def point(text):
        parts = text.split(",")
        try:
            return [float(n) for n in parts] if len(parts) == 3 else None
        except ValueError:
            return None

    if place is None:
        if aim is not None:
            raise ModotError("--at says where a moved camera looks. Give --from x,y,z as well.")
        return {}
    where = point(place)
    if where is None:
        raise ModotError(f"--from needs a place in the game's 3D world as x,y,z, such as 0,5,10. Got '{place}'.")
    return {"from": where, **({"at": point(aim) or aim} if aim is not None else {})}


def unlike_player(session):
    """Says so in a picture's own answer when it isn't drawn the way players see the game."""
    info = session.info() or {}
    return {"not_as_players_see": info["unlike_player"]} if info.get("unlike_player") else {}


def picture_path(session, kind, suffix, out=None):
    """Where a picture goes. Never inside the project, where Godot would import it as an asset."""
    if out:
        return Path(out).resolve()
    folder = picture_folder() / session.folder.name
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{kind}-{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() // 10**6 % 1000:03d}{suffix}"


def film(session, request, fps, out):
    """Plays while recording. Makes a video for people and a sheet of stills for agents."""
    if fps is None:  # a graphics card draws fast enough for smooth films; the processor doesn't
        info = session.info() or {}
        fps = 15 if info.get("potato") else 30
    every = max(round(TICKS / fps), 1)
    video = picture_path(session, "film", ".mp4", out)
    sheet = video.with_name(video.stem + "-sheet.png")
    frames = tempfile.mkdtemp(prefix="modot-film-")
    try:
        return _film_into(session, request, frames, every, video, sheet)
    finally:
        remove_frames(frames)


def remove_frames(frames):
    """When a film ends badly (no answer in time, or stopped), the game may still be writing stills, and a folder
    that fills up while it is removed can't go at once. Tried again while the game stops; whatever stays is left
    to the system's temporary folder, and never hides the error that counts."""
    for wait in (0, 0.1, 0.3, 1, 2):
        time.sleep(wait)
        if not os.path.isdir(frames):
            return
        try:
            shutil.rmtree(frames)
            return
        except OSError:
            continue


def _film_into(session, request, frames, every, video, sheet):
    """Plays while recording into the folder of stills, then makes the sheet and the video from them."""
    request["film"] = {"dir": frames, "every": every, "sheet": str(sheet)}
    result = session.ask(request)
    result["sheet"] = str(sheet)
    result["sheet_seconds"] = [round(f * every / TICKS, 2) for f in result.pop("sheet_frames")]
    result.update(unlike_player(session))
    if shutil.which("ffmpeg") is None:
        result["note"] = "No video: ffmpeg is not installed. The sheet has the stills."
        return result
    made = subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(TICKS / every),
         "-i", f"{frames}/frame_%05d.jpg", "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-pix_fmt", "yuv420p",
         "-movflags", "+faststart", str(video)], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if made.returncode:
        result["note"] = f"No video: {made.stderr.strip()[:300]}"
    else:
        result["video"] = str(video)
    return result


def play_request(args):
    events, ticks = parse_moves(args.moves or "")
    if args.time:
        ticks = round(seconds(args.time) * TICKS)
    elif args.until and not args.moves:
        ticks = 60 * TICKS
    if ticks < 1:
        raise ModotError("Nothing to play. Give moves, or --bot with --for 30s.")
    request = {"cmd": "play", "events": events, "ticks": ticks}
    if args.bot:
        request["bot"] = args.bot
    if args.until:
        request["until"] = args.until
    if args.command == "profile":
        request["profile"] = True
    return request


EVAL_ON = "code execution is on for this session"
EVAL_GRACE = 5  # seconds of real time, beyond eval's --limit, before a game that doesn't answer is ended
DEBUG_OFF = "debug runs any code it is given, so it needs it switched on: modot debug --allow-eval, or MODOT_ALLOW_EVAL=1"


def debug(args, project):
    """Plays a new game of its own under Godot's debugger, which stops at script errors or at given lines, or,
    with --slowest, times every script function."""
    if not (args.code or eval_asked()):
        raise ModotError(DEBUG_OFF)
    request = play_request(args)
    if args.slowest:
        if args.at:
            raise ModotError("--slowest plays without stopping, so it can't take --at.")
        debugger, options = Debugger(0), ["--ignore-error-breaks"]
        request["functions"] = True
    else:
        debugger = Debugger(args.stops, args.watch, args.members)
        places = breakpoints(project, args.at)
        options = ["--breakpoints", ",".join(places), *([] if args.errors else ["--ignore-error-breaks"])] if places else []
    with tempfile.TemporaryDirectory(prefix="modot-debug-") as folder:
        session = Session(project, Path(folder) / "session")
        try:
            session.start(seed=args.seed, scene=args.scene, game_args=args.arg, debugger=debugger, options=options, code=True)
            result = session.ask(request)
        except ModotError as error:
            if not debugger.stops:
                raise
            result = {"errors": error.extra.get("errors", [])}  # closed on purpose, after the last stop
        finally:
            session.stop()
            debugger.close()
    if args.slowest:
        answer = {"ticks": result["ticks"], "slowest": slowest(debugger.output, result["ticks"], args.slowest)}
        return {**answer, "errors": result["errors"]} if result.get("errors") else answer
    answer = {"stops": debugger.stops}
    if not debugger.stops:
        answer["note"] = "Played to the end without stopping" + (" there." if args.at else ": no script errors.")
        answer["ticks"] = result["ticks"]
    if result.get("errors"):
        answer["errors"] = result["errors"]
    return answer


QUIET = ("image", "video", "sheet", "beside", "note", "errors", "not_as_players_see", "potato")


def quiet(result):
    """Only the files made and what is worth a warning, for when the picture is all that is wanted."""
    kept = {key: result[key] for key in QUIET if key in result}
    if isinstance(kept.get("beside"), dict):
        kept["beside"] = kept["beside"]["image"]
    return kept


def run(args):
    if args.command == "new":
        return make.new(args.folder, args.name)
    if args.command == "doc":
        return doc(args.words, args.all)
    if args.command == "serve":
        return web.serve(args.folder, args.port, args.host)
    project = find_project(args.project)
    session = Session.for_project(project, args.session)
    import_now_asked = args.command == "import" and not args.words  # it imports itself, and says what failed
    starts = not import_now_asked and (
        args.command in ("start", "check", "test", "try", "curve", "build", "edit", "project", "move", "uses", "unused", "import", "debug", "export")
        or args.command not in ("stop", "log") and session.info() is None)
    models = convert_models(project) if starts else {}  # models Godot can't import, and model scripts
    imported = import_new(project) if starts else []
    fresh = starts and args.command in ("play", "film", "profile", "look", "feel", "do", "eval")
    result = perform(args, project, session)
    if getattr(args, "quiet", False):
        result = quiet(result)
    if fresh:
        result["note"] = " ".join(filter(None, [
            "No game was running, so this is a new one, from the start.", result.get("note")]))
    if imported:
        result["imported"] = imported if len(imported) <= 12 else f"{len(imported)} files"
    said = {key: models[key][:50] for key in ("converted", "failed", "needs_sculta", "needs_trust") if models.get(key)}
    if said:
        if "needs_sculta" in said:
            said["how"] = NEEDS_SCULTA
        elif "needs_trust" in said:
            said["how"] = needs_trust(models["needs_trust"])
        result["models"] = said
    return result


def perform(args, project, session):
    if args.command == "check":
        return check(project)
    if args.command == "edit":
        return make.edit(project, args.file, args.steps, args.replace)
    if args.command == "move":
        return filing.move(project, args.old, args.new)
    if args.command == "uses":
        return filing.uses(project, args.file)
    if args.command == "unused":
        return filing.unused(project)
    if args.command == "import":
        if args.all and args.words:
            raise ModotError("--all imports everything again, so it takes no files or settings.")
        if args.trust_models and args.words:
            raise ModotError("--trust-models converts models now, so it takes no files or settings.")
        return filing.imports(project, args.words) if args.words else import_now(project, args.all, args.trust_models)
    if args.command == "project":
        return make.settings(project, args.steps)
    if args.command == "build":
        broken = check(project)
        if broken["broken"]:
            raise ModotError("Not built: these files are broken.", broken=broken["broken"], errors=broken.get("errors", []))
        systems = list(args.systems or [])
        wants_web = args.web or "web" in systems
        if (args.threads or args.web_template or args.no_check) and not wants_web:
            raise ModotError("--threads, --web-template and --no-check are for the web build: add --web.")
        web_options = {"threads": args.threads, "template": args.web_template, "check": not args.no_check} if wants_web else None
        systems = [s for s in systems if s != "web"] or ([] if wants_web else [this_system() or "macos"])
        return build(project, systems, Path(args.out).resolve() if args.out else None, args.allow_unchecked, web_options)
    if args.command == "export":
        broken = check(project)
        if broken["broken"]:
            raise ModotError("Not exported: these files are broken.", broken=broken["broken"], errors=broken.get("errors", []))
        return exporting.export(project, args.preset, args.out, args.scene)
    if args.command == "test":
        return run_tests(project, args.tests, seconds(args.limit), args.jobs, args.arg, chosen_user_data(args))
    if args.command == "try":
        return trial.compare(project, args.change, args.seeds, round(seconds(args.time) * TICKS),
                             args.bot, args.jobs, args.arg, args.scene)
    if args.command == "curve":
        bots = [b if b.startswith("res://") else f"res://modot/{b}.gd" for b in args.bots.split(",")]
        return trial.curve(project, bots, args.seeds, round(seconds(args.time) * TICKS),
                           round(seconds(args.slice) * TICKS), args.show, args.jobs, args.arg, args.scene)
    if args.command == "debug":
        refuse_broken(project, session.folder, args.scene)
        return debug(args, project)
    if args.command == "start":
        session.stop()  # a refused start must not leave the old version answering
        elsewhere = [] if args.anyway else refuse_broken(project, session.folder, args.scene)
        code = args.code or eval_asked()
        session.start(seed=args.seed, scene=args.scene, game_args=args.arg,
                      draw=drawing_mode(args.draw), renderer=args.renderer, potato=args.potato, code=code,
                      end_with=os.getppid() if args.end_with_parent else None,
                      max_time=seconds(args.max_time) if args.max_time else None, user_data=chosen_user_data(args))
        result = {"started": str(project), "state": session.ask({"cmd": "feel"}), **({"eval": EVAL_ON} if code else {})}
        if "user_data" in session.info():
            result["user_data"] = session.info()["user_data"]  # this run's own user://, to look at what it saved
        if session.info()["draw"] != "off":
            result["drawing"] = session.info()["screen"]
            result.update(unlike_player(session))
        if elsewhere:
            result["broken_elsewhere"] = elsewhere
            result["note"] = "Started: these broken files are not loaded by the scene or the autoloads. Fix them later."
        errors = read_errors(session.log)
        return {**result, "errors": errors} if errors else result
    if args.command == "log":
        return session.output(args.lines)
    if args.command == "stop":
        return {"stopped": session.stop()}
    if session.info() is None:
        refuse_broken(project, session.folder)
        session.start(draw=drawing_mode(None), code=eval_asked())
    if args.command == "look":
        beside = str(Path(args.beside).resolve()) if args.beside else ""
        return {**shorten(session.ask({"cmd": "look", "node": args.node, "marks": args.marks, "beside": beside,
                                       **camera(args.place, args.at),
                                       "path": str(picture_path(session, "look", ".png", args.out))})),
                **unlike_player(session)}
    if args.command == "feel":
        return session.ask({"cmd": "feel", "node": args.node})
    if args.command == "eval":
        code = sys.stdin.read() if args.code == "-" else args.code
        before = session.ask({"cmd": "feel"})
        limit = seconds(args.limit)
        try:
            # Code that waits is stopped by the game after `limit` of game time. Code that never lets go of the game,
            # such as an endless loop, can only be stopped by ending the game.
            result = session.ask({"cmd": "eval", "code": code.strip("\n"), "ticks": round(limit * TICKS)},
                                 timeout=limit + EVAL_GRACE)
        except Stuck as stuck:
            session.stop()
            raise ModotError(f"The code still held the game after {limit + EVAL_GRACE:g} s, so the game was ended. "
                             "Start it again with modot start --allow-eval, and give slow code longer with --limit.",
                             **stuck.extra) from None
        changed = differences(before, result.pop("state"))
        return {**result, "changed": changed} if changed else result
    if args.command == "do":
        values = []
        for value in args.args:
            try:
                values.append(json.loads(value))
            except json.JSONDecodeError:
                values.append(value)
        return session.ask({"cmd": "do", "name": args.name, "args": values})

    request = play_request(args)
    before = session.ask({"cmd": "feel"})
    if args.command == "film":
        result = film(session, request, args.fps, args.out)
    else:
        result = session.ask(request)
    after = result.pop("state")
    result["changed"] = differences(before, after)
    if "tree" in after and "scene" in after:
        result["note"] = ("This game doesn't report its state, so `changed` can't show much. Look at one node "
                          "with `feel <node>`, or add modot_state(): see docs/fitting-a-game.md")
    return result


def version_text():
    """Which modot, which of its two versions, and which Godot it plays games with."""
    standalone = engine_folder() and not os.environ.get("MODOT_GODOT")
    kind = "standalone" if standalone else "add-on"
    try:
        program = find_godot()
        said = subprocess.run([program, "--version"], capture_output=True, text=True, timeout=60,
                              stdin=subprocess.DEVNULL).stdout.strip().splitlines()
        godot = said[-1].strip() if said else "of an unknown version"
        uses = f"its own Godot {godot}" if standalone else f"Godot {godot} ({program})"
    except (ModotError, OSError, subprocess.TimeoutExpired):
        uses = "no Godot found: set MODOT_GODOT, or put godot on PATH"
    return f"modot {__version__}, {kind}, with {uses}"


class Version(argparse.Action):
    """--version asks Godot for its version only when it is given."""

    def __call__(self, parser, namespace, values, option_string=None):
        print(version_text())
        parser.exit()


class Parser(argparse.ArgumentParser):
    """Says what was wrong with the words as one JSON object, like every other answer."""

    def error(self, message):
        hint = {}
        if "--arg" in message and "expected one argument" in message:
            hint["hint"] = "A game argument that starts with a dash is joined with =: --arg=--zoom=2"
        raise ModotError(f"{self.prog}: {message}", usage=self.format_usage().strip(), **hint)


def user_data_options(command):
    kept = command.add_mutually_exclusive_group()
    kept.add_argument("--keep-user-data", dest="user_data", action="store_const", const="keep", default="fresh",
                      help="use the project's real user:// folder (default: a fresh one for each run)")
    kept.add_argument("--user-data", dest="user_data", metavar="DIR",
                      help="start user:// as a copy of this folder, for a game that needs saved files to begin with")


def chosen_user_data(args):
    return args.user_data if args.user_data in ("fresh", "keep") else str(Path(args.user_data).resolve())


def build_parser():
    parser = Parser(prog="modot", description="Godot, worn by an agent instead of driven.")
    parser.add_argument("--version", action=Version, nargs=0, help="say which modot this is, and which Godot it uses")
    parser.add_argument("-p", "--project", help="Godot project folder (default: here or above)")
    parser.add_argument("--session", help="name for a separate running game, to have several at once (default: $MODOT_SESSION)")
    commands = parser.add_subparsers(dest="command", required=True)

    start = commands.add_parser("start", help="start or restart the game, frozen on its first tick")
    start.add_argument("--seed", type=int)
    start.add_argument("--draw", choices=["auto", "hidden", "window", "off"],
                       help="how look and film can draw (default: $MODOT_DRAW, or auto: hidden if possible, else off)")
    start.add_argument("--renderer", choices=["auto", "project", "compatibility"], default="auto",
                       help="auto: the game's own on the graphics card, OpenGL where there is no card; "
                            "project: always the game's own; compatibility: always OpenGL")
    start.add_argument("--potato", action="store_true",
                       help="draw the light way on purpose: OpenGL, fewer samples, smaller films (default: $MODOT_POTATO)")
    start.add_argument("--scene", help="res:// path of a scene other than the main one")

    start.add_argument("--anyway", action="store_true", help="start even when some scripts are broken")
    start.add_argument("--end-with-parent", action="store_true",
                       help="end the game when the program that ran this command ends, such as a test run "
                            "(default: $MODOT_END_WITH, a process number; otherwise it runs until stop)")
    start.add_argument("--max-time", help="end the game after this long, e.g. 300s or 5m (default: $MODOT_MAX_TIME, in seconds)")
    start.add_argument("--allow-eval", dest="code", action="store_true",
                       help="let this game take eval and play --until, which run any code (default: $MODOT_ALLOW_EVAL)")
    user_data_options(start)

    play = commands.add_parser("play", help="advance the game with inputs, then report what changed")
    movie = commands.add_parser("film", help="like play, but also makes a video and a sheet of stills")
    measure = commands.add_parser("profile", help="like play, but measures frames, draw calls, memory and nodes")
    stop_at = commands.add_parser("debug", help="play a new game, and stop at the first script error or at a line, "
                                                "to see the call stack and every variable")
    for command in (play, movie, measure, stop_at):
        command.add_argument("moves", nargs="?", help="e.g. 'hold right 2s, tap jump, wait 1s'")
        command.add_argument("--bot", nargs="?", const=DEFAULT_BOT, help=f"let a bot play (default {DEFAULT_BOT})")
        command.add_argument("--for", dest="time", help="how long to play, e.g. 30s or 2m")
        command.add_argument("--until", help="stop as soon as this is true, e.g. '$Player.position.x > 500' "
                                             "(without moves or --for: within 1m)")
    movie.add_argument("--fps", type=float, help="pictures per second of play (default 30, or 15 in potato mode)")
    movie.add_argument("--out", help="where to save the .mp4")
    movie.add_argument("--quiet", action="store_true", help="answer with the files only, and warnings")

    look = commands.add_parser("look", help="take a picture of this moment, and list what is where")
    look.add_argument("node", nargs="?", default="", help="zoom in on one thing")
    look.add_argument("--marks", nargs="?", const=True, default=False, metavar="NAMES",
                      help="draw a named box around everything with a name, or only around these names, groups "
                           "or classes, e.g. --marks Player,enemies,Area2D")
    look.add_argument("--beside", help="a picture to put next to the shot, with light numbers for both")
    look.add_argument("--out", help="where to save the .png")
    look.add_argument("--from", dest="place", help="x,y,z: see a 3D game from this place, for this picture only")
    look.add_argument("--at", help="x,y,z or a node the moved camera looks at "
                                   "(default: the node zoomed in on, else the way the game's camera faces)")
    look.add_argument("--quiet", action="store_true", help="answer with the files only, and warnings")

    feel = commands.add_parser("feel", help="the game's state, or one node's")
    feel.add_argument("node", nargs="?", default="")

    code = commands.add_parser("eval", help="run GDScript inside the running game: read, change or call anything")
    code.add_argument("code", help="e.g. '$Player.position.x = 50'. Several lines are fine; - reads them from standard input")
    code.add_argument("--limit", default="10s",
                      help="how long the code may take (default 10s): code that waits is stopped after this much game "
                           "time; code that never lets go of the game, 5 s later in real time, by ending the game")

    stop_at.add_argument("--at", action="append", default=[], help="a script and line, e.g. player.gd:12. Can be repeated")
    stop_at.add_argument("--errors", action="store_true", help="with --at: stop at script errors as well")
    stop_at.add_argument("--stops", type=int, default=1, help="how many stops to report (default 1)")
    stop_at.add_argument("--watch", action="append", default=[], help="an expression to work out at every stop. Can be repeated")
    stop_at.add_argument("--members", action="store_true", help="also list the variables of the object that stopped")
    stop_at.add_argument("--slowest", type=int, nargs="?", const=12, metavar="N",
                         help="don't stop: list the N script functions that took the most time (default 12)")
    stop_at.add_argument("--allow-eval", dest="code", action="store_true",
                         help="switch the debugger on, which runs any code it is given (default: $MODOT_ALLOW_EVAL)")
    stop_at.add_argument("--seed", type=int)
    stop_at.add_argument("--scene", help="res:// path of a scene other than the main one")

    do = commands.add_parser("do", help="call one of the game's own modot_<name> actions")
    do.add_argument("name")
    do.add_argument("args", nargs="*")

    attempt = commands.add_parser("try", help="test a data change against the same seeds, project untouched")
    attempt.add_argument("change", nargs="+", help="file.json:path=value (also *= and +=)")
    attempt.add_argument("--seeds", type=lambda s: [int(x) for x in s.split(",")], default=[1, 2, 3, 4, 5, 6])
    attempt.add_argument("--for", dest="time", default="3m")
    attempt.add_argument("--bot", default=DEFAULT_BOT)
    attempt.add_argument("--jobs", type=int, default=2, help="games to run at once")
    attempt.add_argument("--scene", help="res:// path of the scene to play, such as the level when the game starts on a menu")

    many = commands.add_parser("curve", help="play many runs with different bots and show how they unfold")
    many.add_argument("--bots", default="bot", help="names in res://modot/, e.g. idle,sloppy,bot")
    many.add_argument("--seeds", type=lambda s: [int(x) for x in s.split(",")], default=[1, 2, 3, 4, 5, 6])
    many.add_argument("--for", dest="time", default="5m")
    many.add_argument("--slice", default="30s")
    many.add_argument("--show", type=lambda s: s.split(","), default=[], help="only these metrics")
    many.add_argument("--jobs", type=int, default=2, help="games to run at once")
    many.add_argument("--scene", help="res:// path of the scene to play, such as the level when the game starts on a menu")

    own = commands.add_parser("test", help="run the game's own test scripts in res://tests")
    own.add_argument("tests", nargs="*", help="only these, e.g. rules (default: all)")
    own.add_argument("--limit", default="60s", help="stop a test that takes longer (default 60s)")
    own.add_argument("--jobs", type=int, default=2, help="tests to run at once")
    user_data_options(own)

    explain = commands.add_parser("doc", help="look up Godot's classes, properties, methods and signals")
    explain.add_argument("words", nargs="+", help="Timer, Timer.start, lerp, or words to search for")
    explain.add_argument("--all", action="store_true", help="list what a class inherits as well")

    fresh = commands.add_parser("new", help="make a new project that already runs")
    fresh.add_argument("folder")
    fresh.add_argument("--name", help="the game's name (default: the folder's)")

    edit = commands.add_parser("edit", help="show, make or change a scene or resource")
    edit.add_argument("file", help="a .tscn or .tres in the project")
    edit.add_argument("steps", nargs="*", help="e.g. 'add Sprite2D Body', 'set Body.position = Vector2(1, 2)'. None: show it")
    edit.add_argument("--replace", action="store_true", help="let a 'new' step replace an existing file")

    setup = commands.add_parser("project", help="show or change project settings, input actions and autoloads")
    setup.add_argument("steps", nargs="*", help="e.g. 'action jump key:Space pad:a'. None: show what differs from the defaults")

    shift = commands.add_parser("move", help="move or rename a file or folder, and fix everything that points at it")
    shift.add_argument("old")
    shift.add_argument("new")
    users = commands.add_parser("uses", help="list what uses a file")
    users.add_argument("file")
    commands.add_parser("unused", help="list files nothing seems to use")
    bring = commands.add_parser("import", help="import new art now and say what failed; or show or change import settings")
    bring.add_argument("words", nargs="*", metavar="file or setting=value",
                       help="files to show the settings of, and setting=value to change them, e.g. 'art/*.png' mipmaps/generate=true")
    bring.add_argument("--all", action="store_true", help="also report importable files that failed before, not just what changed")
    bring.add_argument("--trust-models", action="store_true",
                       help="convert models through sculta even where it can't be confined (no bwrap): only for models you trust")

    out = commands.add_parser("export", help="a release build of the project's own export preset, with Godot's export templates")
    out.add_argument("preset", nargs="?", help="the preset's name (default: the first one)")
    out.add_argument("--out", help="where the program goes (default: the preset's export path, else builds/<preset>/)")
    out.add_argument("--scene", help="start this scene instead of the main one: writes an override.cfg beside the program")

    package = commands.add_parser("build", help="package the finished game for people to play")
    package.add_argument("--for", dest="systems", type=lambda s: s.split(","), help=f"any of {','.join(SYSTEMS)}, web (default: this one)")
    package.add_argument("--out", help="folder for the results (default: builds/ in the project)")
    package.add_argument("--allow-unchecked", action="store_true",
                         help="use a downloaded template even when its release has no SHA256SUMS.txt to check it against")

    package.add_argument("--web", action="store_true", help="also (or, without --for, only) a build for the browser: a folder with index.html and a zip")
    package.add_argument("--threads", action="store_true",
                         help="with --web: the threaded player, which needs the page served with COOP and COEP headers (modot serve sets them)")
    package.add_argument("--web-template", help="with --web: Godot's web template zip to use (default: the one in the export templates folder)")
    package.add_argument("--no-check", action="store_true", help="with --web: don't load the build in a headless browser")
    serving = commands.add_parser("serve", help="serve a web build on this computer with the headers browsers need")
    serving.add_argument("folder", help="the build's folder: the <name>-web folder `modot build --web` made")
    serving.add_argument("--port", type=int, default=8060, help="default 8060; 0 picks a free one")
    serving.add_argument("--host", default="127.0.0.1", help="default 127.0.0.1: only this computer")

    for command in (start, attempt, many, own, stop_at):
        command.add_argument("--arg", action="append", default=[], help="extra game argument, e.g. --arg=--meta=2")

    commands.add_parser("check", help="load every script and scene and list what is broken")
    log = commands.add_parser("log", help="the last lines the game printed")
    log.add_argument("--lines", type=int, default=40, help="how many of the last lines (default 40)")
    commands.add_parser("stop", help="close the game")
    for command in commands.choices.values():  # these work after the command as well
        command.add_argument("-p", "--project", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
        command.add_argument("--session", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    return parser


def finite(value):
    """JSON has no infinity: Python would print Infinity, which other programs can't read."""
    if isinstance(value, float) and value != value:
        return "nan"
    if isinstance(value, float) and value in (float("inf"), float("-inf")):
        return "inf" if value > 0 else "-inf"
    if isinstance(value, dict):
        return {key: finite(item) for key, item in value.items()}
    if isinstance(value, list):
        return [finite(item) for item in value]
    return value


def main():
    sys.stdout.reconfigure(encoding="utf-8")  # Windows would refuse to print many letters otherwise
    if getattr(sys, "frozen", False):
        # Standalone modot carries its own libraries. Godot, Xvfb and ffmpeg must use the system's instead.
        for name in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
            before = os.environ.pop(f"{name}_ORIG", None)
            os.environ.pop(name, None)
            if before:
                os.environ[name] = before
    try:
        result = run(build_parser().parse_args())
    except ModotError as error:
        result = {"error": str(error), **error.extra}
    except OSError as error:  # a locked file, a full disk, no permission
        result = {"error": f"{type(error).__name__}: {error}"}
    print(json.dumps(finite(result), ensure_ascii=False))
    sys.exit(1 if "error" in result or result.get("ok") is False else 0)
