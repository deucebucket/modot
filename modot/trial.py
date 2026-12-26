"""Playing many runs at once: `try` compares a change, `curve` shows how runs unfold."""

import json
import re
import statistics
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .platform import ModotError
from .ready import copy_project
from .session import Session

CHANGE = re.compile(r"^(?P<file>[^:]+\.json):(?P<path>[^=*+]+?)(?P<op>[*+]?=)(?P<value>.+)$")


def parse_change(text):
    match = CHANGE.match(text)
    if not match:
        raise ModotError(f"Can't read change '{text}'. Example: data/weapons.json:glock_switch.base_damage*=1.2")
    change = match.groupdict()
    try:
        change["value"] = json.loads(change["value"])
    except json.JSONDecodeError:
        if change["op"] != "=":
            raise ModotError(f"'{text}' needs a number after {change['op']}") from None
    return change


def apply_change(project, change):
    """Edits one value in a JSON file. Lists can be entered by index or by an entry's id."""
    file = (project / change["file"]).resolve()
    if not file.is_relative_to(project.resolve()) or not file.is_file():
        raise ModotError(f"No file {change['file']} in the project.")
    data = json.loads(file.read_text())
    *parents, last = change["path"].split(".")
    spot = data
    for key in parents:
        spot = _step(spot, key)
    if isinstance(spot, list):
        last = _index(spot, last)
    elif not isinstance(spot, dict) or last not in spot:
        raise ModotError(f"No '{change['path']}' in {change['file']}.",
                         options=sorted(spot) if isinstance(spot, dict) else [])
    old, value = spot[last], change["value"]
    if change["op"] != "=":
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (old, value)):
            raise ModotError(f"'{change['path']}' is not a number, so {change['op']} can't be used.")
        value = round(old * value if change["op"] == "*=" else old + value, 6)
    spot[last] = value
    file.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return f"{change['file']}:{change['path']} {old} -> {value}"


def _step(spot, key):
    if isinstance(spot, list):
        return spot[_index(spot, key)]
    if isinstance(spot, dict) and key in spot:
        return spot[key]
    raise ModotError(f"No '{key}' there.", options=sorted(spot) if isinstance(spot, dict) else [])


def _index(items, key):
    for i, item in enumerate(items):
        if isinstance(item, dict) and item.get("id") == key:
            return i
    if key.isdigit() and int(key) < len(items):
        return int(key)
    raise ModotError(f"No entry '{key}'.",
                     options=[i["id"] for i in items if isinstance(i, dict) and "id" in i])


def _run(project, folder, seed, ticks, bot, game_args, scene=None):
    session = Session(project, folder)
    session.start(seed=seed, game_args=game_args, scene=scene)
    try:
        return session.ask({"cmd": "play", "ticks": ticks, "bot": bot})
    finally:
        session.stop()


def _numbers(state):
    return {k: v for k, v in state.items()
            if isinstance(v, (int, float)) and not isinstance(v, bool) and k != "seed"}


def compare(project, changes, seeds, ticks, bot, jobs, game_args=(), scene=None):
    parsed = [parse_change(c) for c in changes]
    with tempfile.TemporaryDirectory(prefix="modot-try-") as temp:
        temp = Path(temp)
        # Both sides run from copies, so editing the real project mid-trial can't skew it.
        copies = {}
        for side in ("before", "after"):
            copies[side] = temp / side
            copy_project(project, copies[side])
        applied = [apply_change(copies["after"], c) for c in parsed]

        def job(item):
            side, seed = item
            return _run(copies[side], temp / f"run-{side}-{seed}", seed, ticks, bot, game_args, scene)

        plan = [(side, seed) for seed in seeds for side in copies]
        with ThreadPoolExecutor(jobs) as pool:
            results = dict(zip(plan, pool.map(job, plan)))

    metrics = {}
    for name in _numbers(results[plan[0]]["state"]):
        pairs = [tuple(results[(side, s)]["state"].get(name, 0) for side in copies) for s in seeds]
        diffs = [after - before for before, after in pairs]
        if not any(diffs):
            continue
        metrics[name] = {
            "before": round(statistics.mean(p[0] for p in pairs), 2),
            "after": round(statistics.mean(p[1] for p in pairs), 2),
            "change": round(statistics.mean(diffs), 2),
            "seeds_up": sum(d > 0 for d in diffs), "seeds_down": sum(d < 0 for d in diffs),
        }
    endings = {side: {} for side in copies}
    for (side, _), result in results.items():
        phase = str(result["state"].get("phase", "over" if result["over"] else "running"))
        endings[side][phase] = endings[side].get(phase, 0) + 1
    report = {"tried": applied, "seeds": seeds, "endings": endings, "metrics": metrics}
    if not metrics:
        report["note"] = "No difference on any seed. The change may not have come into play."
    elif len(seeds) < 5:
        report["note"] = "Few seeds: treat small differences as noise."
    errors = sorted({e for r in results.values() for e in r.get("errors", [])})
    if errors:
        report["errors"] = errors
    _note_waiting(report, results.values())
    return report


def _note_waiting(report, results):
    """Says so when bots had no game to play for part of the runs, as on a menu."""
    waited = [r.get("bot_waited", 0) for r in results]
    if any(waited):
        report["bot_waited"] = {"runs": sum(1 for w in waited if w), "most_ticks": max(waited)}
        report["bot_note"] = next(r["bot_note"] for r in results if r.get("bot_note"))


def _timeline(project, folder, seed, ticks, slice_ticks, bot, game_args, scene=None):
    session = Session(project, folder)
    session.start(seed=seed, game_args=game_args, scene=scene)
    points, errors, played, waited, note = [], [], 0, 0, None
    try:
        while played < ticks:
            result = session.ask({"cmd": "play", "ticks": min(slice_ticks, ticks - played), "bot": bot})
            played += slice_ticks
            points.append(_numbers(result["state"]))
            errors += result.get("errors", [])
            waited += result.get("bot_waited", 0)
            note = note or result.get("bot_note")
            if result["over"]:
                break
    finally:
        session.stop()
    return {"state": result["state"], "over": result["over"], "points": points, "errors": errors,
            "bot_waited": waited, "bot_note": note}


def curve(project, bots, seeds, ticks, slice_ticks, show, jobs, game_args=(), scene=None):
    """Plays every bot on every seed and reports each metric's average at each slice."""
    with tempfile.TemporaryDirectory(prefix="modot-curve-") as temp:
        plan = [(bot, seed) for bot in bots for seed in seeds]

        def job(item):
            bot, seed = item
            folder = Path(temp) / f"run-{plan.index(item)}"
            return _timeline(project, folder, seed, ticks, slice_ticks, bot, game_args, scene)

        with ThreadPoolExecutor(jobs) as pool:
            results = dict(zip(plan, pool.map(job, plan)))
    report = {"slice_seconds": slice_ticks / 60, "bots": {}}
    for bot in bots:
        runs = [results[(bot, seed)] for seed in seeds]
        longest = max(len(r["points"]) for r in runs)
        entry = {"runs": [], "still_playing": [sum(len(r["points"]) > i + 1 or len(r["points"]) == i + 1 and not r["over"] for r in runs)
                                              for i in range(longest)]}
        for seed, run in zip(seeds, runs):
            last = run["state"]
            entry["runs"].append({"seed": seed, "phase": last.get("phase", "over" if run["over"] else "running"),
                                  **{k: v for k, v in run["points"][-1].items() if not show or k in show}})
        for name in show or runs[0]["points"][0]:
            entry[name] = [round(statistics.mean(r["points"][i].get(name, 0) for r in runs
                                                 if len(r["points"]) > i), 1) for i in range(longest)]
        report["bots"][Path(bot).stem] = entry
    errors = sorted({e for r in results.values() for e in r["errors"]})
    if errors:
        report["errors"] = errors
    _note_waiting(report, results.values())
    return report
