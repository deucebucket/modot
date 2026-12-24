"""Starts a game under the harness and talks to it."""

import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import tempfile
import time
from pathlib import Path

HARNESS = Path(__file__).with_name("harness.gd")
STATE_ROOT = Path(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()) / f"modot-{os.getuid()}"


class ModotError(Exception):
    """A problem worth telling the agent about. `extra` is merged into the JSON output."""

    def __init__(self, message, **extra):
        super().__init__(message)
        self.extra = extra


def find_godot():
    chosen = os.environ.get("MODOT_GODOT")
    if chosen and not os.access(chosen, os.X_OK):
        raise ModotError(f"MODOT_GODOT is set to {chosen}, which is not a program that can be run.")
    local = sorted((Path.home() / ".local/share/modot/godot").glob("Godot_v4*"))
    for candidate in [chosen, shutil.which("godot"), shutil.which("godot4"),
                      str(local[-1]) if local else None]:
        if candidate and os.access(candidate, os.X_OK):
            return candidate
    raise ModotError("Godot not found. Put `godot` on PATH or set MODOT_GODOT to the binary. "
                     "Download: https://godotengine.org/download")


def find_project(start):
    path = Path(start or ".").resolve()
    for folder in [path, *path.parents]:
        if (folder / "project.godot").is_file():
            return folder
    raise ModotError(f"No project.godot in {path} or any folder above it.")


def read_errors(log, offset=0):
    """Engine errors from the log, each with its script location, repeats folded together."""
    try:
        with open(log, errors="replace") as handle:
            handle.seek(offset)
            lines = re.sub(r"\x1b\[[0-9;]*m", "", handle.read()).splitlines()
    except FileNotFoundError:
        return []
    found = {}
    for i, line in enumerate(lines):
        if not re.match(r"\s*(SCRIPT ERROR|ERROR|USER ERROR|Parse Error)", line):
            continue
        where = ""
        for later in lines[i + 1:i + 6]:
            match = re.search(r"\((res://[^)]+:\d+)\)", later)
            if match:
                where = match.group(1)
                break
        text = line.strip() + (f"  [{where}]" if where else "")
        found[text] = found.get(text, 0) + 1
    return [text + (f"  x{n}" if n > 1 else "") for text, n in list(found.items())[:15]]


def godot_command(project, *user_args):
    # --fixed-fps makes every loop exactly one tick and lets the game run faster than real time.
    return [find_godot(), "--headless", "--path", str(project), "--fixed-fps", "60",
            "--script", str(HARNESS), "--", *user_args]


class Session:
    """One running game. Its details live in `folder`, so later commands can find it again."""

    def __init__(self, project, folder):
        self.project = project
        self.folder = folder
        self.info_file = folder / "session.json"
        self.log = folder / "game.log"

    @classmethod
    def for_project(cls, project):
        name = re.sub(r"\W+", "_", str(project)).strip("_")
        return cls(project, STATE_ROOT / name)

    def info(self):
        try:
            info = json.loads(self.info_file.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            return None
        try:  # make sure the pid is still our game and not something that reused the number
            command = Path(f"/proc/{info['pid']}/cmdline").read_bytes()
            alive = str(HARNESS).encode() in command
        except FileNotFoundError:
            alive = False
        return info if alive else None

    def start(self, seed=None, scene=None, game_args=()):
        self.stop()
        self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.folder, 0o700)
        ready = self.folder / "ready"
        ready.unlink(missing_ok=True)
        token = secrets.token_hex(16)
        args = [f"--modot-ready={ready}", f"--modot-token={token}"]
        if scene:
            args.append(f"--modot-scene={scene}")
        if seed is not None:
            args.append(f"--seed={seed}")
        args.extend(game_args)
        with open(self.log, "w") as log:
            process = subprocess.Popen(godot_command(self.project, *args), stdin=subprocess.DEVNULL,
                                       stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        deadline = time.time() + 30
        while not (ready.exists() and ready.read_text().strip()):
            if process.poll() is not None or time.time() > deadline:
                process.kill()
                process.wait()
                raise ModotError("The game did not start.", errors=read_errors(self.log))
            time.sleep(0.02)
        info = {"pid": process.pid, "port": int(ready.read_text()), "token": token, "seed": seed}
        self.info_file.touch(mode=0o600)
        self.info_file.write_text(json.dumps(info))
        return info

    def ask(self, request, timeout=600):
        info = self.info()
        if info is None:
            raise ModotError("No game is running. Use `modot start`.")
        offset = self.log.stat().st_size
        try:
            with socket.create_connection(("127.0.0.1", info["port"]), timeout=timeout) as link:
                link.sendall((json.dumps({**request, "token": info["token"]}) + "\n").encode())
                with link.makefile() as stream:
                    line = stream.readline()
        except OSError as error:
            raise ModotError(f"Lost the game: {error}", errors=read_errors(self.log, offset)) from error
        if not line:
            raise ModotError("The game closed mid-command.", errors=read_errors(self.log, offset))
        answer = json.loads(line)
        if "error" in answer:
            raise ModotError(answer.pop("error"), **answer)
        errors = read_errors(self.log, offset)
        if errors:
            answer["errors"] = errors
        return answer

    def stop(self):
        info = self.info()
        if info is None:
            return False
        try:
            self.ask({"cmd": "quit"}, timeout=5)
        except ModotError:
            pass
        for _ in range(50):
            try:  # reaps the process when we are its parent
                os.waitpid(info["pid"], os.WNOHANG)
            except ChildProcessError:
                pass
            if self.info() is None:
                break
            time.sleep(0.05)
        else:
            os.kill(info["pid"], signal.SIGKILL)
        self.info_file.unlink(missing_ok=True)
        return True


def check(project):
    """Loads every script and scene once and reports what is broken."""
    with tempfile.TemporaryDirectory(prefix="modot-check-") as folder:
        report, log = Path(folder) / "report.json", Path(folder) / "log"
        with open(log, "w") as out:
            subprocess.run(godot_command(project, f"--modot-check={report}"), stdin=subprocess.DEVNULL,
                           stdout=out, stderr=subprocess.STDOUT, timeout=120)
        errors = read_errors(log)
        if not report.exists():
            raise ModotError("Godot could not load the project.", errors=errors)
        result = json.loads(report.read_text())
        result["ok"] = not result["broken"] and not errors
        if errors:
            result["errors"] = errors
        return result
