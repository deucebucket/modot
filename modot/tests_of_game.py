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
IS_TEST = re.compile(r"^extends\s+(SceneTree|MainLoop)\b", re.M)
GRACE = 3  # seconds a test may keep going after a script error, which usually means it is stuck


def find_tests(project, wanted):
    if wanted:
        found = []
        for name in wanted:
            options = [project / name, project / "tests" / name, project / "tests" / f"{name}.gd"]
            match = next((o for o in options if o.is_file()), None)
            if match is None:
                raise ModotError(f"No test '{name}'.", tests=[t.stem for t in find_tests(project, [])])
            found.append(match)
        return found
    found = [f for folder in ("tests", "test") for f in sorted((project / folder).rglob("*.gd"))
             if IS_TEST.search(f.read_text(encoding="utf-8", errors="replace"))]
    if not found:
        raise ModotError("No tests. Put scripts that extend SceneTree in res://tests. "
                         "See docs/fitting-a-game.md#tests")
    return found


def run_test(project, script, limit, game_args, user_data="fresh"):
    source = script.read_text(encoding="utf-8", errors="replace")
    asked = OPTIONS.search(source)
    command = [find_godot(project), "--headless", "--path", str(project), "--fixed-fps", "60", "--script",
               "res://" + script.relative_to(project).as_posix(), "--",
               *(asked[1].split() if asked else []), *game_args]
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
              "seconds": round(time.monotonic() - began, 1)}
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
    scripts = find_tests(project, wanted)
    with ThreadPoolExecutor(jobs) as pool:
        results = list(pool.map(lambda s: run_test(project, s, limit, game_args, user_data), scripts))
    names = [s.relative_to(project).with_suffix("").as_posix() for s in scripts]
    return {"ok": all(r["ok"] for r in results), "passed": sum(r["ok"] for r in results), "of": len(results),
            "tests": dict(zip(names, results))}
