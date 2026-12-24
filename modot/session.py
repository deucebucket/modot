"""Starts a game under the harness and talks to it."""

import json
import os
import re
import secrets
import signal
import socket
import subprocess
import tempfile
import time
from pathlib import Path

from .platform import (NO_DRAWING, ModotError, detached, drawing_options, find_godot, game_environment,
                       session_folder, start_display, wait_until_gone)

PIPES = {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "stderr": subprocess.STDOUT}
HARNESS = Path(__file__).with_name("harness.gd")


def find_project(start):
    path = Path(start or ".").resolve()
    for folder in [path, *path.parents]:
        if (folder / "project.godot").is_file():
            return folder
    raise ModotError(f"No project.godot in {path} or any folder above it.")


def read_errors(log, offset=0):
    """Engine errors from the log, each with its script location, repeats folded together."""
    try:
        with open(log, encoding="utf-8", errors="replace") as handle:
            handle.seek(offset)
            lines = re.sub(r"\x1b\[[0-9;]*m", "", handle.read()).splitlines()
    except FileNotFoundError:
        return []
    found = {}
    for i, line in enumerate(lines):
        if not re.match(r"\s*(SCRIPT ERROR|ERROR|USER ERROR|Parse Error)", line):
            continue
        if "Could not load global script cache" in line:
            continue  # the trimmed Godot says this about every game without a class_name, and nothing is wrong
        where = ""
        for later in lines[i + 1:i + 6]:
            match = re.search(r"\((res://[^)]+:\d+)\)", later)
            if match:
                where = match.group(1)
                break
        text = line.strip() + (f"  [{where}]" if where else "")
        found[text] = found.get(text, 0) + 1
    return [text + (f"  x{n}" if n > 1 else "") for text, n in list(found.items())[:15]]


def godot_command(project, *user_args, draw="off", renderer="auto"):
    # --fixed-fps makes every loop exactly one tick and lets the game run faster than real time.
    return [find_godot(), *drawing_options(draw, renderer), "--path", str(project), "--fixed-fps", "60",
            "--script", str(HARNESS), "--", *user_args]


class Session:
    """One running game. Its details live in `folder`, so later commands can find it again."""

    def __init__(self, project, folder):
        self.project = project
        self.folder = folder
        self.info_file = folder / "session.json"
        self.log = folder / "game.log"
        self._process = None  # set when this very command started the game

    @classmethod
    def for_project(cls, project, name=None):
        """The project's session, or one of several going at once when they have names."""
        name = name or os.environ.get("MODOT_SESSION") or ""
        if name and not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", name):
            raise ModotError(f"Can't name a session '{name}'. Use letters, digits, - and _.")
        folder = session_folder(project)
        return cls(project, folder.with_name(f"{folder.name}@{name}") if name else folder)

    def info(self):
        """Details of the running game, or None. Asking the game itself works on every system."""
        try:
            info = json.loads(self.info_file.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            return None
        try:
            reply = self._send(info, {"cmd": "ping"}, timeout=3)
        except TimeoutError:
            return info  # it accepted the connection but is busy playing
        except OSError:
            return None
        return info if reply else None

    def start(self, seed=None, scene=None, game_args=(), draw="off", renderer="auto", debugger=None, options=()):
        self.stop()
        self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.folder, 0o700)
        ready = self.folder / "ready"
        ready.unlink(missing_ok=True)
        token = secrets.token_hex(16)
        args = [f"--modot-ready={ready.as_posix()}", f"--modot-token={token}"]
        if scene:
            args.append(f"--modot-scene={scene}")
        if seed is not None:
            args.append(f"--seed={seed}")
        args.extend(game_args)
        if draw != "off":
            args.append(f"--modot-draw={draw}")
        command = godot_command(self.project, *args, draw=draw, renderer=renderer)
        if debugger:
            command[1:1] = ["--debug", *options]
        env, display = game_environment(), None
        if draw == "hidden":
            display, env["DISPLAY"] = start_display(self.folder / "display.log")
        if debugger:
            process = subprocess.Popen(command, **PIPES, env=env, **detached())
            debugger.attach(process, open(self.log, "wb"))
        else:
            with open(self.log, "w") as log:
                process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log,
                                           stderr=subprocess.STDOUT, env=env, **detached())
        deadline = time.time() + 60
        while not (ready.exists() and ready.read_text().strip()):
            if process.poll() is not None or time.time() > deadline:
                for started in filter(None, (process, display)):
                    started.kill()
                    started.wait()
                raise ModotError("The game did not start.", errors=read_errors(self.log), log=str(self.log))
            time.sleep(0.02)
        info = {"pid": process.pid, "port": int(ready.read_text()), "token": token, "seed": seed, "draw": draw}
        self.info_file.touch(mode=0o600)
        self.info_file.write_text(json.dumps(info))
        self._process = process
        return info

    def _send(self, info, request, timeout):
        with socket.create_connection(("127.0.0.1", info["port"]), timeout=timeout) as link:
            link.sendall((json.dumps({**request, "token": info["token"]}) + "\n").encode())
            with link.makefile(encoding="utf-8") as stream:
                return stream.readline()

    def ask(self, request, timeout=600):
        info = self.info()
        if info is None:
            raise ModotError("No game is running. Use `modot start`.")
        offset = self.log.stat().st_size
        try:
            line = self._send(info, request, timeout)
        except OSError as error:
            raise ModotError(f"Lost the game: {error}", errors=read_errors(self.log, offset)) from error
        if not line:
            raise ModotError("The game closed mid-command.", errors=read_errors(self.log, offset))
        answer = json.loads(line)
        if "error" in answer:
            if answer["error"] == "cannot draw":
                answer["error"] = NO_DRAWING
            errors = read_errors(self.log, offset)
            raise ModotError(answer.pop("error"), **answer, **({"errors": errors} if errors else {}))
        errors = read_errors(self.log, offset)
        if errors:
            answer["errors"] = errors
        if request["cmd"] == "eval":
            printed = self._printed(offset)
            if printed:
                answer["printed"] = printed
        return answer

    def _printed(self, offset):
        """What the game printed, without errors and their details."""
        with open(self.log, encoding="utf-8", errors="replace") as log:
            log.seek(offset)
            text = re.sub(r"\x1b\[[0-9;]*m", "", log.read())
        text = re.sub(r"^\s*(SCRIPT ERROR|USER ERROR|USER WARNING|ERROR|WARNING|SCRIPT WARNING):.*\n(?:\s+(?:at: |GDScript backtrace|\[\d+\]).*\n?)*", "", text, flags=re.M)
        return text.strip("\n")[:4000]

    def stop(self):
        info = self.info()
        if info is None:
            self.info_file.unlink(missing_ok=True)
            return False
        try:
            self._send(info, {"cmd": "quit"}, timeout=5)
        except OSError:
            pass
        for _ in range(100):
            if not self._listening(info):
                break
            time.sleep(0.05)
        else:
            os.kill(info["pid"], getattr(signal, "SIGKILL", signal.SIGTERM))
        if self._process and self._process.pid == info["pid"]:
            self._process.wait(timeout=30)
        else:
            wait_until_gone(info["pid"])
        self.info_file.unlink(missing_ok=True)
        return True

    @staticmethod
    def _listening(info):
        try:
            socket.create_connection(("127.0.0.1", info["port"]), timeout=1).close()
        except OSError:
            return False
        return True


def check(project):
    """Loads every script and scene once and reports what is broken."""
    with tempfile.TemporaryDirectory(prefix="modot-check-") as folder:
        report, log = Path(folder) / "report.json", Path(folder) / "log"
        with open(log, "w") as out:
            subprocess.run(godot_command(project, f"--modot-check={report.as_posix()}"), stdin=subprocess.DEVNULL,
                           stdout=out, stderr=subprocess.STDOUT, timeout=120, env=game_environment())
        errors = sorted(read_errors(log), key=lambda line: "Could not" in line)  # causes before consequences
        if not report.exists():
            raise ModotError("Godot could not load the project.", errors=errors)
        result = json.loads(report.read_text())
        result["ok"] = not result["broken"] and not errors
        if errors:
            result["errors"] = errors
        return result
