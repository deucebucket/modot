"""The modot command line. Every command prints one JSON object and exits 0 on success."""

import argparse
import json
import re
import sys

from . import __version__, trial
from .session import ModotError, Session, check, find_project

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


def run(args):
    project = find_project(args.project)
    if args.command == "check":
        return check(project)
    if args.command == "try":
        return trial.compare(project, args.change, args.seeds, round(seconds(args.time) * TICKS),
                             args.bot, args.jobs, args.arg)
    if args.command == "curve":
        bots = [b if b.startswith("res://") else f"res://modot/{b}.gd" for b in args.bots.split(",")]
        return trial.curve(project, bots, args.seeds, round(seconds(args.time) * TICKS),
                           round(seconds(args.slice) * TICKS), args.show, args.jobs, args.arg)
    session = Session.for_project(project)
    if args.command == "start":
        session.start(seed=args.seed, scene=args.scene, game_args=args.arg)
        return {"started": str(project), "state": session.ask({"cmd": "feel"})}
    if args.command == "stop":
        return {"stopped": session.stop()}
    if session.info() is None:
        session.start()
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
    result = session.ask(request)
    after = result.pop("state")
    result["changed"] = differences(before, after)
    return result


def build_parser():
    parser = argparse.ArgumentParser(prog="modot", description="Godot, worn by an agent instead of driven.")
    parser.add_argument("--version", action="version", version=f"modot {__version__}")
    parser.add_argument("-p", "--project", help="Godot project folder (default: here or above)")
    commands = parser.add_subparsers(dest="command", required=True)

    start = commands.add_parser("start", help="start or restart the game, frozen on its first tick")
    start.add_argument("--seed", type=int)
    start.add_argument("--scene", help="res:// path of a scene other than the main one")

    play = commands.add_parser("play", help="advance the game with inputs, then report what changed")
    play.add_argument("moves", nargs="?", help="e.g. 'hold right 2s, tap jump, wait 1s'")
    play.add_argument("--bot", nargs="?", const=DEFAULT_BOT, help=f"let a bot play (default {DEFAULT_BOT})")
    play.add_argument("--for", dest="time", help="how long to play, e.g. 30s or 2m")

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

    for command in (start, attempt, many):
        command.add_argument("--arg", action="append", default=[], help="extra game argument, e.g. --arg=--meta=2")

    commands.add_parser("check", help="load every script and scene and list what is broken")
    commands.add_parser("stop", help="close the game")
    return parser


def main():
    args = build_parser().parse_args()
    try:
        result = run(args)
    except ModotError as error:
        result = {"error": str(error), **error.extra}
    print(json.dumps(result, ensure_ascii=False))
    sys.exit(1 if "error" in result or result.get("ok") is False else 0)
