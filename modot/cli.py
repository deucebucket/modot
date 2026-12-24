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
from . import filing, make
from .package import SYSTEMS, build, this_system
from .platform import ModotError, drawing_mode, picture_folder
from .ready import import_new, refuse_broken
from .session import Session, check, find_project, read_errors
from .tests_of_game import run_tests

TICKS = 60
DEFAULT_BOT = "res://modot/bot.gd"


def seconds(text):
    match = re.fullmatch(r"(\d+(?:\.\d+)?)(ms|s|m)?", text.strip())
    if not match:
        raise ModotError(f"Can't read the time '{text}'. Use 500ms, 2s or 3m.")
    return float(match[1]) * {"ms": 0.001, "s": 1, "m": 60, None: 1}[match[2]]


def parse_moves(text):
    """'hold right+up 2s, tap jump, wait 1s' -> (input events, total ticks)."""
    events, tick = [], 0
    for step in filter(None, (s.strip() for s in text.split(","))):
        verb, *rest = step.split()
        if verb == "wait" and len(rest) == 1:
            tick += round(seconds(rest[0]) * TICKS)
            continue
        if verb == "hold" and len(rest) == 2:
            length = max(round(seconds(rest[1]) * TICKS), 1)
        elif verb == "tap" and len(rest) == 1:
            length = 3
        elif len(step.split()) == 1:  # a bare action is a tap
            rest, length = [verb], 3
        else:
            raise ModotError(f"Can't read '{step}'. Use: hold right 2s, tap jump, wait 1s")
        for action in rest[0].split("+"):
            events.append({"tick": tick, "action": action, "down": True})
            events.append({"tick": tick + length, "action": action, "down": False})
        tick += length + (1 if verb != "hold" else 0)
    return events, tick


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


def picture_path(session, kind, suffix, out=None):
    """Where a picture goes. Never inside the project, where Godot would import it as an asset."""
    if out:
        return Path(out).resolve()
    folder = picture_folder() / session.folder.name
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{kind}-{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() // 10**6 % 1000:03d}{suffix}"


def film(session, request, fps, out):
    """Plays while recording. Makes a video for people and a sheet of stills for agents."""
    every = max(round(TICKS / fps), 1)
    video = picture_path(session, "film", ".mp4", out)
    sheet = video.with_name(video.stem + "-sheet.png")
    with tempfile.TemporaryDirectory(prefix="modot-film-") as frames:
        request["film"] = {"dir": frames, "every": every, "sheet": str(sheet)}
        result = session.ask(request)
        result["sheet"] = str(sheet)
        result["sheet_seconds"] = [round(f * every / TICKS, 2) for f in result.pop("sheet_frames")]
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


def run(args):
    if args.command == "new":
        return make.new(args.folder, args.name)
    project = find_project(args.project)
    session = Session.for_project(project, args.session)
    starts = args.command in ("start", "check", "test", "try", "curve", "build", "edit", "project", "move", "uses", "unused", "import") \
        or args.command != "stop" and session.info() is None
    imported = import_new(project) if starts else []
    fresh = starts and args.command in ("play", "film", "look", "feel", "do")
    result = perform(args, project, session)
    if fresh:
        result["note"] = " ".join(filter(None, [
            "No game was running, so this is a new one, from the start.", result.get("note")]))
    if imported:
        result["imported"] = imported if len(imported) <= 12 else f"{len(imported)} files"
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
        return filing.imports(project, args.words)
    if args.command == "project":
        return make.settings(project, args.steps)
    if args.command == "build":
        broken = check(project)
        if broken["broken"]:
            raise ModotError("Not built: these files are broken.", broken=broken["broken"], errors=broken.get("errors", []))
        return build(project, args.systems or [this_system() or "macos"], Path(args.out).resolve() if args.out else None)
    if args.command == "test":
        return run_tests(project, args.tests, seconds(args.limit), args.jobs, args.arg)
    if args.command == "try":
        return trial.compare(project, args.change, args.seeds, round(seconds(args.time) * TICKS),
                             args.bot, args.jobs, args.arg)
    if args.command == "curve":
        bots = [b if b.startswith("res://") else f"res://modot/{b}.gd" for b in args.bots.split(",")]
        return trial.curve(project, bots, args.seeds, round(seconds(args.time) * TICKS),
                           round(seconds(args.slice) * TICKS), args.show, args.jobs, args.arg)
    if args.command == "start":
        session.stop()  # a refused start must not leave the old version answering
        if not args.anyway:
            refuse_broken(project, session.folder)
        session.start(seed=args.seed, scene=args.scene, game_args=args.arg,
                      draw=drawing_mode(args.draw), renderer=args.renderer)
        result = {"started": str(project), "state": session.ask({"cmd": "feel"})}
        errors = read_errors(session.log)
        return {**result, "errors": errors} if errors else result
    if args.command == "stop":
        return {"stopped": session.stop()}
    if session.info() is None:
        refuse_broken(project, session.folder)
        session.start(draw=drawing_mode(None))
    if args.command == "look":
        return shorten(session.ask({"cmd": "look", "node": args.node, "marks": args.marks,
                                    "path": str(picture_path(session, "look", ".png", args.out))}))
    if args.command == "feel":
        return session.ask({"cmd": "feel", "node": args.node})
    if args.command == "do":
        values = []
        for value in args.args:
            try:
                values.append(json.loads(value))
            except json.JSONDecodeError:
                values.append(value)
        return session.ask({"cmd": "do", "name": args.name, "args": values})

    events, ticks = parse_moves(args.moves or "")
    if args.time:
        ticks = round(seconds(args.time) * TICKS)
    if ticks < 1:
        raise ModotError("Nothing to play. Give moves, or --bot with --for 30s.")
    request = {"cmd": "play", "events": events, "ticks": ticks}
    if args.bot:
        request["bot"] = args.bot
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


def build_parser():
    parser = argparse.ArgumentParser(prog="modot", description="Godot, worn by an agent instead of driven.")
    parser.add_argument("--version", action="version", version=f"modot {__version__}")
    parser.add_argument("-p", "--project", help="Godot project folder (default: here or above)")
    parser.add_argument("--session", help="name for a separate running game, to have several at once (default: $MODOT_SESSION)")
    commands = parser.add_subparsers(dest="command", required=True)

    start = commands.add_parser("start", help="start or restart the game, frozen on its first tick")
    start.add_argument("--seed", type=int)
    start.add_argument("--draw", choices=["auto", "hidden", "window", "off"],
                       help="how look and film can draw (default: $MODOT_DRAW, or auto: hidden if possible, else off)")
    start.add_argument("--renderer", choices=["auto", "project", "compatibility"], default="auto",
                       help="auto: the game's own in a window, OpenGL when hidden")
    start.add_argument("--scene", help="res:// path of a scene other than the main one")

    start.add_argument("--anyway", action="store_true", help="start even when some scripts are broken")

    play = commands.add_parser("play", help="advance the game with inputs, then report what changed")
    movie = commands.add_parser("film", help="like play, but also makes a video and a sheet of stills")
    for command in (play, movie):
        command.add_argument("moves", nargs="?", help="e.g. 'hold right 2s, tap jump, wait 1s'")
        command.add_argument("--bot", nargs="?", const=DEFAULT_BOT, help=f"let a bot play (default {DEFAULT_BOT})")
        command.add_argument("--for", dest="time", help="how long to play, e.g. 30s or 2m")
    movie.add_argument("--fps", type=float, default=15, help="pictures per second of play (default 15)")
    movie.add_argument("--out", help="where to save the .mp4")

    look = commands.add_parser("look", help="take a picture of this moment, and list what is where")
    look.add_argument("node", nargs="?", default="", help="zoom in on one thing")
    look.add_argument("--marks", action="store_true", help="draw a named box around everything")
    look.add_argument("--out", help="where to save the .png")

    feel = commands.add_parser("feel", help="the game's state, or one node's")
    feel.add_argument("node", nargs="?", default="")

    do = commands.add_parser("do", help="call one of the game's own modot_<name> actions")
    do.add_argument("name")
    do.add_argument("args", nargs="*")

    attempt = commands.add_parser("try", help="test a data change against the same seeds, project untouched")
    attempt.add_argument("change", nargs="+", help="file.json:path=value (also *= and +=)")
    attempt.add_argument("--seeds", type=lambda s: [int(x) for x in s.split(",")], default=[1, 2, 3, 4, 5, 6])
    attempt.add_argument("--for", dest="time", default="3m")
    attempt.add_argument("--bot", default=DEFAULT_BOT)
    attempt.add_argument("--jobs", type=int, default=2, help="games to run at once")

    many = commands.add_parser("curve", help="play many runs with different bots and show how they unfold")
    many.add_argument("--bots", default="bot", help="names in res://modot/, e.g. idle,sloppy,bot")
    many.add_argument("--seeds", type=lambda s: [int(x) for x in s.split(",")], default=[1, 2, 3, 4, 5, 6])
    many.add_argument("--for", dest="time", default="5m")
    many.add_argument("--slice", default="30s")
    many.add_argument("--show", type=lambda s: s.split(","), default=[], help="only these metrics")
    many.add_argument("--jobs", type=int, default=2, help="games to run at once")

    own = commands.add_parser("test", help="run the game's own test scripts in res://tests")
    own.add_argument("tests", nargs="*", help="only these, e.g. rules (default: all)")
    own.add_argument("--limit", default="60s", help="stop a test that takes longer (default 60s)")
    own.add_argument("--jobs", type=int, default=2, help="tests to run at once")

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
    bring = commands.add_parser("import", help="show or change how art, sound and fonts are imported")
    bring.add_argument("words", nargs="+", metavar="file or setting=value", help="e.g. 'art/*.png' mipmaps/generate=true")

    package = commands.add_parser("build", help="package the finished game for people to play")
    package.add_argument("--for", dest="systems", type=lambda s: s.split(","), help=f"any of {','.join(SYSTEMS)} (default: this one)")
    package.add_argument("--out", help="folder for the results (default: builds/ in the project)")

    for command in (start, attempt, many, own):
        command.add_argument("--arg", action="append", default=[], help="extra game argument, e.g. --arg=--meta=2")

    commands.add_parser("check", help="load every script and scene and list what is broken")
    commands.add_parser("stop", help="close the game")
    for command in commands.choices.values():  # these work after the command as well
        command.add_argument("-p", "--project", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
        command.add_argument("--session", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    return parser


def main():
    sys.stdout.reconfigure(encoding="utf-8")  # Windows would refuse to print many letters otherwise
    if getattr(sys, "frozen", False):
        # Standalone modot carries its own libraries. Godot, Xvfb and ffmpeg must use the system's instead.
        for name in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
            before = os.environ.pop(f"{name}_ORIG", None)
            os.environ.pop(name, None)
            if before:
                os.environ[name] = before
    args = build_parser().parse_args()
    try:
        result = run(args)
    except ModotError as error:
        result = {"error": str(error), **error.extra}
    except OSError as error:  # a locked file, a full disk, no permission
        result = {"error": f"{type(error).__name__}: {error}"}
    print(json.dumps(result, ensure_ascii=False))
    sys.exit(1 if "error" in result or result.get("ok") is False else 0)
