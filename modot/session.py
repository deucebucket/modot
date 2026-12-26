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

from .platform import (NO_DRAWING, RENDERERS, ModotError, detached, drawing_options, find_godot, game_environment,
                       potato_asked, private_folder, session_folder, start_display, gone, command_line, began,
                       own_user_data, opengl_only, missing_libraries, missing_said, MAC)

HARNESS = Path(__file__).with_name("harness.gd")


def find_project(start):
    path = Path(start or ".").resolve()
    for folder in [path, *path.parents]:
        if (folder / "project.godot").is_file():
            return folder
    raise ModotError(f"No project.godot in {path} or any folder above it.")


# The .NET build of Godot says this at every start when .NET is not installed. It is about Godot, not the game.
DOTNET_LOADER = "modules/mono/mono_gd/"
DOTNET_NOTE = ("This is the .NET build of Godot, and it could not load .NET. GDScript is fine; C# scripts won't "
               "load. Install .NET, or use the standard build of Godot.")


# What Godot prints as it quits when something was still held, such as a resource in a static variable. It is an
# ERROR line, yet the game ran and ended: it must not make `check` or `build` fail.
EXIT_NOTICE = re.compile(r"^\s*ERROR: \d+ resources still in use at exit")


def _log_lines(log, offset=0):
    try:
        with open(log, encoding="utf-8", errors="replace") as handle:
            handle.seek(offset)
            return re.sub(r"\x1b\[[0-9;]*m", "", handle.read()).splitlines()
    except FileNotFoundError:
        return []


def _without_dotnet(lines):
    return any(".NET: Failed to load hostfxr" in line for line in lines)


def dotnet_missing(log):
    """True when the log shows the .NET build of Godot failing to load .NET."""
    return _without_dotnet(_log_lines(log))


def read_errors(log, offset=0):
    """Engine errors from the log, each with its script location, repeats folded together."""
    lines = _log_lines(log, offset)
    without_dotnet = _without_dotnet(lines)
    found = {}
    for i, line in enumerate(lines):
        if not re.match(r"\s*(SCRIPT ERROR|ERROR|USER ERROR|Parse Error)", line):
            continue
        if "Could not load global script cache" in line:
            continue  # the trimmed Godot says this about every game without a class_name, and nothing is wrong
        if EXIT_NOTICE.search(line):
            continue  # Godot's count of what was not freed when it quit: the game had already run
        if without_dotnet and any(DOTNET_LOADER in later for later in lines[i + 1:i + 3]):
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


def godot_command(project, *user_args, draw="off", renderer="auto"):
    # --fixed-fps makes every loop exactly one tick and lets the game run faster than real time.
    program = find_godot(project)
    return [program, *drawing_options(draw, renderer, program), "--path", str(project), "--fixed-fps", "60",
            "--script", str(HARNESS), "--", *user_args]


class Stuck(ModotError):
    """The game took longer to answer than it was given."""


class Session:
    """One running game. Its details live in `folder`, so later commands can find it again."""

    def __init__(self, project, folder):
        self.project = project
        self.folder = folder
        self.info_file = folder / "session.json"
        self._lifetime = []  # what ends the game besides stop, as arguments for it
        self.log = folder / "game.log"
        self._process = None  # set when this very command started the game
        self._user_data = "fresh"  # each start has a user:// of its own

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

    def start(self, seed=None, scene=None, game_args=(), draw="off", renderer="auto", potato=False, debugger=None, options=(),
              code=False, end_with=None, max_time=None, user_data="fresh"):
        """Starts the game. When it draws: on the graphics card with the game's own renderer if there is a card,
        otherwise, or when `potato` is asked for, the light way: OpenGL, by the processor if need be. With a
        `debugger`, the game runs under Godot's own debugger, with these `options`, and talks to it through pipes.
        Only with `code` does the game take eval, play --until and the debugger, which run any code.
        The game ends itself when its project or session folder is deleted; also, with `end_with`, when that process
        ends, and with `max_time`, after so many seconds. They default to $MODOT_END_WITH and $MODOT_MAX_TIME.
        Each start has a fresh user:// of its own; `user_data` "keep" gives the project's real one, and a folder's
        path a copy of that folder."""
        self._user_data = user_data
        end_with = end_with or os.environ.get("MODOT_END_WITH") or None
        max_time = max_time or os.environ.get("MODOT_MAX_TIME") or None
        self._lifetime = [*([f"--modot-end-with={int(end_with)}"] if end_with else []),
                          *([f"--modot-max-time={float(max_time):g}"] if max_time else [])]
        potato = draw != "off" and (potato or potato_asked())
        info = self._start(seed, scene, game_args, draw, "potato" if potato else renderer, debugger, options, code)
        if draw == "off":
            return info
        screen = self._ask_quietly({"cmd": "screen"})
        if (not potato and renderer == "auto" and draw == "hidden" and screen["software"]
                and screen.get("renderer") != "gl_compatibility"):
            info = self._start(seed, scene, game_args, draw, "potato", code=code)  # no card: OpenGL is far lighter there
            screen = self._ask_quietly({"cmd": "screen"})
        wanted = project_renderer(self.project)
        held = wanted != "gl_compatibility" and opengl_only(find_godot(self.project))
        only = "the Godot that standalone modot uses for this game has OpenGL only"
        if potato or screen["software"]:
            why = "asked for" if potato else "the processor draws here, not a graphics card"
            if held and not potato:
                why += f", and {only}"
            info["potato"] = (f"Potato mode, {why}: drawn the light way, with {RENDERERS.get(screen.get('renderer'), 'OpenGL')} "
                              f"on {screen['adapter']}, fewer samples. Don't judge light, shadows or effects by it.")
            self._ask_quietly({"cmd": "potato"})
        elif screen.get("renderer", wanted) != wanted:
            if renderer == "compatibility":
                why = "as asked"
            elif held:
                why = f"because {only}"
            else:
                why = "because the graphics driver has no Vulkan here" + (" or Metal" if MAC else "")
            info["unlike_player"] = (f"Not what the player sees: drawn with {RENDERERS.get(screen['renderer'], screen['renderer'])} "
                                     f"{why}, and the game uses {RENDERERS.get(wanted, wanted)}. "
                                     "Light, shadows and effects may differ.")
        info["screen"] = screen
        private_write(self.info_file, json.dumps(info))
        return info

    def _ask_quietly(self, request):
        info = json.loads(self.info_file.read_text())
        return json.loads(self._send(info, request, timeout=60))

    def _start(self, seed, scene, game_args, draw, renderer, debugger=None, options=(), code=False):
        self.stop()
        private_folder(self.folder)
        ready = self.folder / "ready"
        ready.unlink(missing_ok=True)
        # Whoever has the token can command the game, so it goes in a file only this user can read, which the game
        # deletes once read. Command lines are not secret: any user of the computer can list them.
        token = secrets.token_hex(16)
        token_file = self.folder / "token"
        private_write(token_file, token)
        args = [f"--modot-ready={ready.as_posix()}", f"--modot-token-file={token_file.as_posix()}",
                *self._lifetime]
        if scene:
            args.append(f"--modot-scene={scene}")
        if seed is not None:
            args.append(f"--seed={seed}")
        args.extend(game_args)
        if draw != "off":
            args.append(f"--modot-draw={draw}")
        if code:
            args.append("--modot-allow-eval=on")
        command = godot_command(self.project, *args, draw=draw, renderer=renderer)
        if debugger:
            command[1:1] = ["--debug", *options]
        env, display = game_environment(), None
        user = None
        if self._user_data != "keep":
            user = own_user_data(env, self.project, self.folder / "user",
                                 None if self._user_data == "fresh" else self._user_data)
        if draw == "hidden":
            display, env["DISPLAY"] = start_display(self.folder / "display.log")
        if debugger:
            process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=subprocess.STDOUT, env=env, **detached())
            debugger.attach(process, open(self.log, "wb"))
        else:
            with open(self.log, "w") as log:
                process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log,
                                           stderr=subprocess.STDOUT, env=env, **detached())
        deadline = time.time() + 60
        try:
            while not (ready.exists() and ready.read_text().strip()):
                if process.poll() is not None or time.time() > deadline:
                    for started in filter(None, (process, display)):
                        started.kill()
                        started.wait()
                    needed = missing_libraries(self.log)
                    if needed:  # on Linux, what Xvfb doesn't bring
                        raise ModotError(f"The game did not start: {missing_said(needed)}", errors=read_errors(self.log),
                                         log=str(self.log), **needed)
                    raise ModotError("The game did not start.", errors=read_errors(self.log), log=str(self.log))
                time.sleep(0.02)
        finally:
            token_file.unlink(missing_ok=True)  # the game has read it by now, or never will
        info = {"pid": process.pid, "port": int(ready.read_text()), "token": token, "seed": seed, "draw": draw, "eval": code,
                "began": began(process.pid), **({"user_data": str(user)} if user else {})}
        private_write(self.info_file, json.dumps(info))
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
        except TimeoutError as error:
            raise Stuck(f"The game didn't answer within {timeout:g} s.", errors=read_errors(self.log, offset)) from error
        except OSError as error:
            raise ModotError(f"Lost the game: {error}", errors=read_errors(self.log, offset)) from error
        if not line:
            raise ModotError("The game closed mid-command.", errors=read_errors(self.log, offset))
        answer = json.loads(line)
        if info.get("potato"):
            answer["potato"] = info["potato"]
        errors = read_errors(self.log, offset)
        if "error" in answer:
            if answer["error"] == "cannot draw":
                answer["error"] = NO_DRAWING
            if errors and "errors" not in answer:
                answer["errors"] = errors
            raise ModotError(answer.pop("error"), **answer)
        if errors:
            answer["errors"] = errors
        if request["cmd"] == "eval":
            printed = self._printed(offset)
            if printed:
                answer["printed"] = printed
        return answer

    def _printed(self, offset):
        """What the game printed, without its errors and their details."""
        text = "\n".join(_log_lines(self.log, offset)) + "\n"
        text = re.sub(r"^\s*(SCRIPT ERROR|USER ERROR|USER WARNING|ERROR|WARNING|SCRIPT WARNING):.*\n"
                      r"(?:\s+(?:at: |GDScript backtrace|\[\d+\]).*\n?)*", "", text, flags=re.M)
        return text.strip("\n")[:4000]

    def output(self, count=40):
        """The last lines the game printed, also after it ended, until the next start."""
        if not self.log.exists():
            raise ModotError("No game has run in this session yet. Use `modot start`.")
        lines = _log_lines(self.log)
        return {"lines": lines[-max(count, 1):], "of": len(lines), "running": self.info() is not None}

    def stop(self):
        """Ends the game for certain, even one stuck in an endless loop: asks it to quit, then has the system end
        it, then kills it. Only this session's own process, by its number, never by name."""
        try:
            info = json.loads(self.info_file.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            return False
        pid = info["pid"]
        mine = self._process is not None and self._process.pid == pid
        if not mine:
            mine = not gone(pid, 0) and self._is_game(info)
        if mine:
            try:
                self._send(info, {"cmd": "quit"}, timeout=2)
            except OSError:
                pass  # stuck, or already gone
            for how in (signal.SIGTERM, getattr(signal, "SIGKILL", signal.SIGTERM)):
                if self._ended(pid, 3):
                    break
                try:
                    os.kill(pid, how)
                except OSError:
                    pass
            if not self._ended(pid, 10):
                raise ModotError(f"Could not end the game, process {pid}.")
        self.info_file.unlink(missing_ok=True)
        return mine

    def _is_game(self, info):
        """The process number may belong to another program by now. It is this session's game if its command line
        names this session's folder, or, on Windows, where that can't be read, if it began when the game did."""
        line = command_line(info["pid"])
        if line is None:
            return info.get("began") is not None and info["began"] == began(info["pid"])
        return f"--modot-ready={(self.folder / 'ready').as_posix()}" in line

    def _ended(self, pid, seconds):
        if self._process is not None and self._process.pid == pid:
            try:
                self._process.wait(timeout=seconds)  # also clears it from the list of this command's children
            except subprocess.TimeoutExpired:
                return False
            return True
        return gone(pid, seconds)


def private_write(path, text):
    """Writes a file that only this user can read, even if one was there before."""
    path.unlink(missing_ok=True)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
        out.write(text)


def project_renderer(project):
    """The renderer the game is made for, as players get it on a computer."""
    text = (project / "project.godot").read_text(encoding="utf-8", errors="replace")
    section = re.search(r"^\[rendering\]$(.*?)(?=^\[|\Z)", text, re.M | re.S)
    found = section and re.search(r'^renderer/rendering_method="(\w+)"', section[1], re.M)
    return found[1] if found else "forward_plus"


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
        if dotnet_missing(log):
            result["note"] = DOTNET_NOTE
        return result
