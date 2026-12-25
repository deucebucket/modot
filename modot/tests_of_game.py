"""`modot test`: runs a game's own test scripts, several at once, and never waits on a stuck one."""

import re
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .platform import ModotError, find_godot, game_environment, own_user_data
from .session import read_errors

OPTIONS = re.compile(r"^##?\s*modot:\s*(.+)$", re.M)  # "## modot: --seed=5" in a test: arguments it needs
NOT_A_TEST = re.compile(r"^#+\s*modot:\s*not a test\s*$", re.M)  # a helper or repro script kept beside the tests
LIMIT = re.compile(r"limit\s+(\d+(?:\.\d+)?)\s*(ms|s|m)?")  # "# modot: limit 15m": the test's own time limit
IS_TEST = re.compile(r"^extends\s+(SceneTree|MainLoop)\b", re.M)
GRACE = 3  # seconds a test may keep going after a script error, which usually means it is stuck


def find_tests(project, wanted, skipped=None):
    """The test scripts: these by name, or every script in res://tests and res://test that extends SceneTree, but
    those marked `# modot: not a test`, which go in `skipped`."""
    if wanted:
        found = []
        for name in wanted:
            options = [project / name, project / "tests" / name, project / "tests" / f"{name}.gd"]
            match = next((o for o in options if o.is_file()), None)
            if match is None:
                raise ModotError(f"No test '{name}'.", tests=[t.stem for t in find_tests(project, [])])
            found.append(match)
        return found
    found = []
    for script in (f for folder in ("tests", "test") for f in sorted((project / folder).rglob("*.gd"))):
        source = script.read_text(encoding="utf-8", errors="replace")
        if not IS_TEST.search(source):
            continue
        if NOT_A_TEST.search(source):
            if skipped is not None:
                skipped.append(script)
            continue
        found.append(script)
    if not found:
        raise ModotError("No tests. Put scripts that extend SceneTree in res://tests. "
                         "See docs/fitting-a-game.md#tests",
                         **({"skipped": [s.relative_to(project).as_posix() for s in skipped]} if skipped else {}))
    return found


def header(source):
    """What a test says about itself in its `# modot:` lines: arguments, and its own time limit."""
    arguments, limit = [], None
    for line in OPTIONS.findall(source):
        own = LIMIT.fullmatch(line.strip())
        if line.strip() == "not a test":
            continue
        if own:
            limit = float(own[1]) * {"ms": 0.001, "s": 1, "m": 60, None: 1}[own[2]]
        else:
            arguments += line.split()
    return arguments, limit


def run_test(project, script, limit, game_args, user_data="fresh"):
    source = script.read_text(encoding="utf-8", errors="replace")
    asked, own_limit = header(source)
    limit = own_limit or limit  # the test knows best how long it takes
    command = [find_godot(project), "--headless", "--path", str(project), "--fixed-fps", "60", "--script",
               "res://" + script.relative_to(project).as_posix(), "--", *asked, *game_args]
    began = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="modot-test-") as folder:
        log = Path(folder) / "log"
        env = game_environment()
        if user_data != "keep":  # tests side by side never share saved files, nor find an earlier run's
            own_user_data(env, project, Path(folder) / "user", None if user_data == "fresh" else user_data)
        with open(log, "w") as out:
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                       env=env)
        failed_at, stuck = None, False
        while process.poll() is None:
            time.sleep(0.05)
            now = time.monotonic()
            if failed_at is None and "SCRIPT ERROR" in log.read_text(encoding="utf-8", errors="replace"):
                failed_at = now
            if now - began > limit or failed_at and now - failed_at > GRACE:
                stuck = True
                process.kill()
                process.wait()
        errors = read_errors(log)
        said = [line for line in log.read_text(encoding="utf-8", errors="replace").splitlines()
                if line.strip() and not line.startswith("Godot Engine")]
    result = {"ok": process.returncode == 0 and not stuck and not errors,
              "seconds": round(time.monotonic() - began, 1), "limit": round(limit, 3)}
    if stuck:
        result["stopped"] = "stuck after a script error" if failed_at else f"still running after {limit:g} seconds"
    elif process.returncode:
        result["exit_code"] = process.returncode
    if not result["ok"]:
        result["output"] = said[-30:]
    elif said:
        result["said"] = said[-1]
    if errors:
        result["errors"] = errors
    return result


def run_tests(project, wanted, limit, jobs, game_args=(), user_data="fresh"):
    skipped = []
    scripts = find_tests(project, wanted, skipped)
    with ThreadPoolExecutor(jobs) as pool:
        results = list(pool.map(lambda s: run_test(project, s, limit, game_args, user_data), scripts))
    name = lambda s: s.relative_to(project).with_suffix("").as_posix()
    report = {"ok": all(r["ok"] for r in results), "passed": sum(r["ok"] for r in results), "of": len(results),
              "tests": {name(s): r for s, r in zip(scripts, results)}}
    if skipped:
        report["skipped"] = [name(s) for s in skipped]  # marked "not a test": said, so that nothing is silent
    return report
