"""Runs against real Godot and the tiny game in tests/game."""

import base64
import getpass
import hashlib
import io
import json
import os
import platform
import plistlib
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
import zipfile
import zlib
from pathlib import Path
from unittest import mock

from modot import exporting, filing, icons, make, package, ready, trial, web
from modot.cli import build_parser, camera, differences, film, main, parse_moves, shorten
from modot.debugging import Debugger, breakpoints
from modot.doc import doc
from modot.platform import ModotError, drawing_mode, find_godot, game_environment, gone, start_display
from modot.ready import files, import_new, import_now, refuse_broken
from modot.platform import find_xvfb, missing_libraries
from modot.session import Session, check, find_project, dotnet_missing, project_renderer, read_errors
from modot.tests_of_game import run_tests

# Every game the tests start ends with the test run, even one that is broken off, and within 10 minutes at most.
os.environ.setdefault("MODOT_END_WITH", str(os.getpid()))
os.environ.setdefault("MODOT_MAX_TIME", "600")

# How to draw in tests: hidden, window, or off to skip them where there is no screen.
DRAW = os.environ.get("MODOT_TEST_DRAW") or drawing_mode(None)
GAME = Path(__file__).with_name("game")
EXE = ".exe" if sys.platform == "win32" else ""


class Moves(unittest.TestCase):
    def test_a_film_that_ends_badly_is_cleared_away(self):
        """The game no longer answers, but is still writing stills when the film gives up: the folder of stills
        goes all the same, and the error that counts is the one about the game."""
        import threading
        from modot.session import Stuck
        folder = {}
        writer = None

        def write(frames):
            end = time.monotonic() + 1
            count = 0
            while time.monotonic() < end:
                try:
                    (Path(frames) / f"frame_{count:05d}.jpg").write_bytes(b"still")
                except OSError:  # the folder is gone, as it is for the game
                    return
                count += 1

        class StillFilming:
            def ask(self, request):
                nonlocal writer
                folder["frames"] = request["film"]["dir"]
                writer = threading.Thread(target=write, args=(folder["frames"],))
                writer.start()
                time.sleep(0.2)
                raise Stuck("The game didn't answer within 600 s.")

        with tempfile.TemporaryDirectory() as out:
            with self.assertRaises(Stuck):
                film(StillFilming(), {"cmd": "play", "events": [], "ticks": 60}, 10, Path(out) / "film.mp4")
        writer.join()
        self.assertFalse(Path(folder["frames"]).exists())

    def test_quiet_keeps_the_files_and_the_warnings(self):
        from modot.cli import build_parser, quiet
        self.assertTrue(build_parser().parse_args(["look", "--quiet"]).quiet)
        self.assertTrue(build_parser().parse_args(["film", "hold right 1s", "--quiet"]).quiet)
        said = {"image": "a.png", "size": [10, 10], "things": [{"name": "Box"}] * 300, "errors": ["ERROR: x"],
                "beside": {"image": "a-beside.png", "shot": {}, "reference": {}}, "not_as_players_see": "OpenGL"}
        self.assertEqual(quiet(said), {"image": "a.png", "errors": ["ERROR: x"], "beside": "a-beside.png",
                                       "not_as_players_see": "OpenGL"})
        film = {"video": "a.mp4", "sheet": "s.png", "sheet_seconds": [0, 1], "changed": {"x": 1}, "note": "n"}
        self.assertEqual(quiet(film), {"video": "a.mp4", "sheet": "s.png", "note": "n"})

    def test_wrong_words_get_one_json_answer(self):
        def modot(*words):
            done = subprocess.run([sys.executable, "-m", "modot", *words], capture_output=True, text=True, encoding="utf-8",
                                  cwd=GAME.parent.parent)
            return done.returncode, json.loads(done.stdout)
        code, answer = modot("start", "--arg", "--zoom=2")
        self.assertEqual(code, 1)
        self.assertIn("--arg=--zoom=2", answer["hint"])  # a game argument that starts with a dash needs the =
        code, answer = modot("start", "--no-such-thing")
        self.assertEqual(code, 1)
        self.assertIn("--no-such-thing", answer["error"])
        self.assertTrue(answer["usage"].startswith("usage: modot"))

    def test_camera_places(self):
        self.assertEqual(camera(None, None), {})
        self.assertEqual(camera("1,2.5,-3", None), {"from": [1, 2.5, -3]})
        self.assertEqual(camera(" 1, 2, 3", "0,0,-1"), {"from": [1, 2, 3], "at": [0, 0, -1]})
        self.assertEqual(camera("1,2,3", "Level/Crate"), {"from": [1, 2, 3], "at": "Level/Crate"})
        with self.assertRaisesRegex(ModotError, "x,y,z"):
            camera("1,2", None)
        with self.assertRaisesRegex(ModotError, "--from"):
            camera(None, "Crate")

    def test_hold_then_tap(self):
        events, ticks = parse_moves("hold right+up 2s, wait 500ms, jump")
        self.assertEqual([(e["tick"], e["action"], e["down"]) for e in events], [
            (0, "right", True), (120, "right", False), (0, "up", True), (120, "up", False),
            (150, "jump", True), (153, "jump", False)])
        self.assertEqual(ticks, 154)

    def test_keys_mouse_and_text(self):
        events, ticks = parse_moves('hold key:w+mouse:right 1s, turn 30 -6 50ms, type "a, b"')
        self.assertEqual(events[:4], [{"tick": 0, "key": "w", "down": True}, {"tick": 60, "key": "w", "down": False},
                                      {"tick": 0, "button": "right", "down": True}, {"tick": 60, "button": "right", "down": False}])
        self.assertEqual([e["move"] for e in events if "move" in e], [[10, -2]] * 3)
        self.assertEqual("".join(e["text"] for e in events if "text" in e), "a, b")
        self.assertEqual(ticks, 67)
        events, _ = parse_moves("drag 0 0 to 10 20 2, scroll down 2")
        self.assertEqual([e for e in events if "point" in e], [{"tick": 0, "point": [0, 0]}])
        self.assertEqual(sum(e.get("button") == "wheel_down" and e["down"] for e in events), 2)

    def test_strength_key_combinations_and_fingers(self):
        events, _ = parse_moves("hold right@0.5+key:ctrl+shift+s+mouse:left 1s, key shift+1")
        self.assertEqual([e for e in events if e["down"]], [
            {"tick": 0, "action": "right", "down": True, "strength": 0.5}, {"tick": 0, "key": "ctrl+shift+s", "down": True},
            {"tick": 0, "button": "left", "down": True}, {"tick": 60, "key": "shift+1", "down": True}])
        events, ticks = parse_moves("touch Start 1s, swipe 0 0 to 30 -15 50ms")
        self.assertEqual(events[:2], [{"tick": 0, "touch": True, "down": True, "point": "Start"},
                                      {"tick": 60, "touch": True, "down": False}])
        self.assertEqual([e["move"] for e in events if "move" in e], [[10, -5]] * 3)
        self.assertEqual((events[-1], ticks), ({"tick": 65, "touch": True, "down": False}, 66))
        for text in ("hold right@2 1s", "hold right@half 1s", "hold key:w@0.5 1s", "touch", "swipe 1 2 3 4"):
            with self.assertRaises(ModotError):
                parse_moves(text)

    def test_breakpoints_are_named_as_godot_names_them(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            (project / "my scripts").mkdir()
            (project / "my scripts/player.gd").write_text("extends Node\n\n# hello\nfunc _ready():\n\tpass\n")
            for place in ("my scripts/player.gd:5", "./my scripts/player.gd:5", "res://my scripts/player.gd:5",
                          str(project / "my scripts/player.gd") + ":5"):
                self.assertEqual(breakpoints(project, [place]), ["res://my%20scripts/player.gd:5"])
            for place in ("my scripts/player.gd:3", "my scripts/player.gd:2", "player.gd:5", "my scripts/player.gd", "../x.gd:1"):
                with self.assertRaises(ModotError):
                    breakpoints(project, [place])

    def test_the_renderer_a_game_is_made_for(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            (project / "project.godot").write_text('[application]\nconfig/name="x"\n')
            self.assertEqual(project_renderer(project), "forward_plus")
            (project / "project.godot").write_text('[rendering]\nrenderer/rendering_method="gl_compatibility"\n'
                                                   'renderer/rendering_method.mobile="gl_compatibility"\n')
            self.assertEqual(project_renderer(project), "gl_compatibility")

    def test_nonsense_is_refused(self):
        for text in ("hold right", "fly to the moon", "hold right soon", "hold pedal:left 1s", "turn left",
                     'type hello', 'type "open', "drag 1 2 3 4", "scroll sideways"):
            with self.assertRaises(ModotError):
                parse_moves(text)

    def test_differences(self):
        self.assertEqual(differences({"a": 1, "b": [1]}, {"a": 1, "b": [2, 3]}),
                         {"b[0]": [1, 2], "b[1]": [None, 3]})

    def test_crowds_are_listed_once(self):
        crowd = [{"name": "runner", "type": "mark", "rect": [i * 10, 0, 5, 5]} for i in range(4)]
        boss = {"name": "boss", "type": "mark", "rect": [500, 0, 9, 9]}
        self.assertEqual(shorten({"seen": [boss, *crowd]})["seen"], [boss, {
            "name": "runner", "type": "mark", "count": 4, "rects": [[0, 0, 5, 5], [10, 0, 5, 5], [20, 0, 5, 5], [30, 0, 5, 5]]}])
        self.assertEqual(shorten({"seen": [boss, *crowd], "crop": [490, 0, 50, 50]})["seen"], [boss])

    @unittest.skipIf(sys.platform in ("win32", "darwin"), "Linux's libraries")
    def test_a_missing_library_is_named_with_its_package(self):
        """On a bare Linux, Xvfb alone doesn't bring all Godot opens to draw. The answer names the package (#119)."""
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "log"
            log.write_text("ERROR: Can't load XCursor dynamically.\n   at: DisplayServerX11 (platform/linuxbsd/x11/display_server_x11.cpp:6690)\n"
                           "libfontconfig.so.1: cannot open shared object file: No such file or directory\n"  # Godot does without
                           "ERROR: Can't load Xinput2 dynamically.\n"
                           "ERROR: Unable to create DisplayServer, all display drivers failed.\n")
            display = Path(folder) / "display.log"
            display.write_text("Xvfb: error while loading shared libraries: libGL.so.1: cannot open shared object file: No such file or directory\n")
            with mock.patch("shutil.which", lambda name: "/usr/bin/apt" if name == "apt" else None):
                self.assertEqual(missing_libraries(log, display), {"missing": ["libXcursor.so.1", "libXi.so.6", "libGL.so.1"],
                                                                   "install": "apt install libxcursor1 libxi6 libgl1"})
            with mock.patch("shutil.which", lambda name: None):  # no package manager modot knows: all three ways
                self.assertEqual(missing_libraries(log)["install"], "apt install libxcursor1 libxi6 (Debian, Ubuntu); "
                                 "dnf install libXcursor libXi (Fedora); pacman -S libxcursor libxi (Arch)")
            log.write_text("ERROR: Unable to create DisplayServer, all display drivers failed.\n")
            self.assertEqual(missing_libraries(log, Path(folder) / "none"), {})
            # A game that can't open a library says so when it doesn't start.
            godot = Path(folder) / "godot"
            godot.write_text("#!/bin/sh\necho \"ERROR: Can't load XCursor dynamically.\"\nexit 1\n")
            godot.chmod(0o755)
            game = Path(folder) / "game"
            shutil.copytree(GAME, game)
            with mock.patch.dict(os.environ, {"MODOT_GODOT": str(godot)}), \
                    mock.patch("shutil.which", lambda name: "/usr/bin/dnf" if name == "dnf" else None):
                session = Session(game, Path(folder) / "session")
                with self.assertRaises(ModotError) as caught:
                    session.start()
            self.assertIn("libXcursor.so.1 is missing. Install it: dnf install libXcursor", str(caught.exception))
            self.assertEqual(caught.exception.extra["missing"], ["libXcursor.so.1"])

    def test_dotnet_loader_noise_is_not_a_game_error(self):
        """The .NET build of Godot without .NET installed complains at every start, about itself."""
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "log"
            log.write_text(
                "ERROR: sh: line 1: dotnet: command not found\n\n"
                "   at: try_get_dotnet_root_from_command_line (modules/mono/mono_gd/gd_mono.cpp:119)\n"
                "ERROR: .NET: One of the dependent libraries is missing.\n"
                "   at: find_hostfxr (modules/mono/mono_gd/gd_mono.cpp:179)\n\n"
                "(zenity:1): Gtk-WARNING **: Failed to open display\n"
                "ERROR: .NET: Failed to load hostfxr\n"
                "   at: initialize (modules/mono/mono_gd/gd_mono.cpp:673)\n"
                "SCRIPT ERROR: Invalid call.\n"
                "          at: _ready (res://main.gd:3)\n")
            self.assertEqual(read_errors(log), ["SCRIPT ERROR: Invalid call.  [res://main.gd:3]"])
            self.assertTrue(dotnet_missing(log))
            log.write_text("ERROR: .NET: Failed to load project assembly.\n   at: load (modules/mono/mono_gd/gd_mono.cpp:9)\n")
            self.assertFalse(dotnet_missing(log))
            self.assertEqual(len(read_errors(log)), 1)  # with .NET there, its errors count

    def test_the_exit_notice_is_not_an_error(self):
        """Godot counts what was still held when it quit. The game had run: that alone makes nothing fail (#118)."""
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "log"
            log.write_text("ERROR: 1 resources still in use at exit (run with --verbose for details).\n"
                           "   at: clear (core/io/resource.cpp:810)\n")
            self.assertEqual(read_errors(log), [])
            log.write_text("ERROR: Something real.\n   at: f (res://main.gd:3)\n"
                           "ERROR: 12 resources still in use at exit (run with --verbose for details).\n")
            self.assertEqual(read_errors(log), ["ERROR: Something real.  [res://main.gd:3]"])


class Playing(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.game = Path(temp.name) / "game"
        shutil.copytree(GAME, self.game)
        self.session = Session(self.game, Path(temp.name) / "session")
        self.addCleanup(self.session.stop)

    def test_a_game_ends_when_its_project_is_deleted(self):
        self.session.start()
        pid = self.session.info()["pid"]
        shutil.rmtree(self.game, ignore_errors=True)  # Windows keeps the folder the game runs in, but not its files
        self.assertTrue(gone(pid, 10), "the game outlived its project")

    @unittest.skipIf(sys.platform == "win32", "Windows doesn't delete a folder with the game's log open in it")
    def test_a_game_ends_when_its_session_is_deleted(self):
        self.session.start()
        pid = self.session.info()["pid"]
        shutil.rmtree(self.session.folder)
        self.assertTrue(gone(pid, 10), "the game outlived its session")

    def test_a_game_ends_after_its_max_time(self):
        self.session.start(max_time=3)
        self.assertTrue(gone(self.session.info()["pid"], 13))

    def starter(self, *words, end_with=True):
        """Starts the game from a program of its own, as a person or a test run would, and returns that program
        and the game's process number."""
        env = {k: v for k, v in os.environ.items() if k not in ("MODOT_END_WITH", "MODOT_MAX_TIME")}
        command = [sys.executable, "-m", "modot", "start", *(["--end-with-parent"] if end_with else []),
                   "-p", str(self.game), "--session", "starter", "--draw", "off"]
        program = subprocess.Popen([sys.executable, "-c", "import subprocess, sys, time\n"
                                    f"subprocess.run({command!r}, stdout=subprocess.DEVNULL)\nprint('started', flush=True)\n"
                                    "time.sleep(120)\n"], stdout=subprocess.PIPE, text=True, env=env,
                                   cwd=GAME.parent.parent)
        self.addCleanup(program.wait)
        self.addCleanup(program.kill)
        session = Session.for_project(find_project(self.game), "starter")  # as the command finds it: /private/var, long names
        self.addCleanup(session.stop)
        self.assertEqual(program.stdout.readline().strip(), "started")
        return program, session.info()["pid"]

    def test_with_end_with_parent_the_game_ends_with_its_starter(self):
        program, pid = self.starter()
        self.assertFalse(gone(pid, 5), "the game ended with the start command, not with its starter")
        program.kill()
        program.wait()
        self.assertTrue(gone(pid, 10), "the game outlived its starter")

    def test_a_game_outlives_its_starter_by_default(self):
        program, pid = self.starter(end_with=False)
        program.kill()
        program.wait()
        self.assertFalse(gone(pid, 6), "the game ended with whoever started it")

    def test_plays_exact_ticks_and_freezes_between_commands(self):
        self.session.start()
        events, ticks = parse_moves("hold right 1s, wait 1s")
        result = self.session.ask({"cmd": "play", "events": events, "ticks": ticks})
        self.assertEqual(result["state"], {"x": 120, "steps": 120})
        self.assertEqual(self.session.ask({"cmd": "feel"})["steps"], 120)

    def test_real_controllers_are_hidden(self):
        """Can only fail on a computer with a controller plugged in, so also checks that the setting is passed on."""
        main = self.game / "main.gd"
        main.write_text(main.read_text().replace("func modot_state() -> Dictionary:\n	return {", """func modot_state() -> Dictionary:
	return {"pads": Input.get_connected_joypads().size(), "hidden": OS.has_environment("SDL_GAMECONTROLLER_IGNORE_DEVICES_EXCEPT"), """))
        self.session.start()
        state = self.session.ask({"cmd": "play", "ticks": 60})["state"]
        self.assertEqual((state["pads"], state["hidden"]), (0, True))

    @unittest.skipUnless(sys.platform.startswith("linux"), "a zombie is read from /proc, which only Linux has")
    def test_a_process_nobody_waited_for_counts_as_ended(self):
        """In a container whose first process doesn't reap children, a stopped game stays listed as defunct."""
        script = ("import subprocess, sys, time\n"
                  "child = subprocess.Popen([sys.executable, '-c', 'pass'])\n"
                  "print(child.pid, flush=True)\n"
                  "time.sleep(60)\n")  # the parent never waits for its child
        parent = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, text=True)
        try:
            child = int(parent.stdout.readline())
            for _ in range(100):  # until the child has ended
                if Path(f"/proc/{child}/stat").read_text().rpartition(")")[2].split()[0] == "Z":
                    break
                time.sleep(0.05)
            self.assertTrue(Path(f"/proc/{child}").exists())  # still listed
            self.assertTrue(gone(child, 1))
        finally:
            parent.kill()
            parent.wait()

    @unittest.skipUnless(sys.platform.startswith("linux"), "reads the command line from /proc, which only Linux has")
    def test_the_token_is_not_on_the_command_line(self):
        self.session.start()
        info = self.session.info()
        command = Path(f"/proc/{info['pid']}/cmdline").read_bytes()
        self.assertIn(b"--modot-ready", command)  # the right process
        self.assertNotIn(info["token"].encode(), command)

    def test_only_the_token_commands_the_game(self):
        self.session.start()
        info = self.session.info()
        self.assertFalse((self.session.folder / "token").exists())  # read and deleted
        if os.name == "posix":
            self.assertEqual(self.session.folder.stat().st_mode & 0o777, 0o700)
            self.assertEqual(self.session.info_file.stat().st_mode & 0o777, 0o600)
        right = info["token"]
        flip = lambda i: right[:i] + ("1" if right[i] == "0" else "0") + right[i + 1:]
        for wrong in ("0" * 32, flip(0), flip(len(right) - 1), right.upper(), right[:-1], right + "0", right + "\0", "",
                      None, 12345, [right]):
            with self.subTest(wrong=wrong):
                self.assertEqual(self.session._send({**info, "token": wrong}, {"cmd": "do", "name": "leave"}, timeout=10), "")
        self.assertEqual(self.session.ask({"cmd": "feel"})["x"], 0)  # nothing was done

    def test_the_token_is_compared_in_constant_time(self):
        """Timing can't be measured reliably in a test, so this reads the harness: the token is never compared with
        == or !=, which stop at the first byte that differs, and the comparing loop always runs to the end."""
        harness = (Path(package.__file__).with_name("harness.gd")).read_text()
        self.assertIsNone(re.search(r"[!=]=\s*_token\b|\b_token\s*[!=]=", harness))
        body = re.search(r"^func _is_token\(.*?\n((?:\t.*\n|\n)+)", harness, re.M)[1].rstrip("\n").split("\n")
        loop = next(i for i, line in enumerate(body) if line.startswith("\tfor "))
        self.assertEqual(body[loop], "\tfor i in wanted.size():")  # every byte of the right token, whatever was given
        self.assertEqual(body[loop + 1:], ["\t\tdiffers |= wanted[i] ^ (got[i] if i < got.size() else 0)", "\treturn differs == 0"])
        before = [line.strip() for line in body[:loop]]
        self.assertEqual([line for line in before if re.search(r"\b(return|break|continue)\b", line)], ["return false"])
        self.assertEqual(before[before.index("return false") - 1], "if not given is String or _token.length() < 32:")
        self.assertIn("var differs := wanted.size() ^ got.size()", before)

    def test_stop_leaves_other_programs_alone(self):
        """The game's process number can belong to another program by the time stop comes, if the game ended
        some other way. stop must then leave that program be."""
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        self.session.folder.mkdir(parents=True, exist_ok=True)
        self.session.info_file.write_text(json.dumps({"pid": other.pid, "port": 9, "token": "0" * 32, "began": 1}))
        self.assertIs(self.session.stop(), False)
        self.assertIsNone(other.poll())  # still running
        self.assertFalse(self.session.info_file.exists())
        other.kill()  # by its own number, which this test holds
        self.assertEqual(other.wait(timeout=10), other.returncode)

    def test_strangers_cant_cut_off_the_client(self):
        """Any user of the computer can connect. Until a connection sends the right token, it is kept aside."""
        self.session.start()
        info = self.session.info()
        request = (json.dumps({"cmd": "play", "events": [], "ticks": 30, "token": info["token"]}) + "\n").encode()
        with socket.create_connection(("127.0.0.1", info["port"]), timeout=10) as client, \
                socket.create_connection(("127.0.0.1", info["port"]), timeout=10) as silent, \
                socket.create_connection(("127.0.0.1", info["port"]), timeout=10) as wrong:
            client.sendall(request[:20])  # the client has begun to ask
            time.sleep(0.3)
            wrong.sendall(b'{"cmd": "feel", "token": "' + b"0" * len(info["token"]) + b'"}\n')
            time.sleep(0.3)
            client.sendall(request[20:])
            self.assertEqual(json.loads(client.makefile(encoding="utf-8").readline())["ticks"], 30)
            self.assertEqual(wrong.makefile(encoding="utf-8").readline(), "")
            silent.settimeout(0.5)
            with self.assertRaises(TimeoutError):
                silent.recv(1)  # kept aside, not answered, not taken as the client
        self.assertEqual(self.session.ask({"cmd": "feel"})["steps"], 30)

    def send(self, data, source="127.0.0.1", to="127.0.0.1"):
        """Sends bytes to the game as anyone could, and returns its answer, or "" when it closed the connection."""
        with socket.socket() as link:
            link.settimeout(10)
            link.bind((source, 0))
            link.connect((to, self.session.info()["port"]))
            try:
                link.sendall(data)
                return link.makefile(encoding="utf-8").readline()
            except ConnectionError:  # closed before it read a word: reset, or on Windows also aborted (WinError 10053)
                return ""

    def test_messages_without_the_token_or_a_command(self):
        self.session.start()
        token = self.session.info()["token"]
        leave = {"cmd": "do", "name": "leave"}
        for message in (json.dumps(leave), "not json", "[1, 2]", '{"token": "' + token + '", "cmd": ', "",
                        json.dumps({**leave, "token": token})[:-1] + ', "token": "x"}'):
            with self.subTest(message=message):
                self.assertEqual(self.send((message + "\n").encode()), "")
        for message in ({"token": token}, {"token": token, "cmd": 5}, {"token": token, "cmd": None}):
            with self.subTest(message=message):
                self.assertIn("needs a", json.loads(self.send((json.dumps(message) + "\n").encode()))["error"])
        # Every message needs the token, not only a connection's first.
        with socket.create_connection(("127.0.0.1", self.session.info()["port"]), timeout=10) as link:
            answers = link.makefile(encoding="utf-8")
            link.sendall((json.dumps({"cmd": "feel", "token": token}) + "\n").encode())
            self.assertIn('"x"', answers.readline())
            link.sendall((json.dumps(leave) + "\n").encode())
            self.assertEqual(answers.readline(), "")
        self.assertEqual(self.session.ask({"cmd": "feel"})["x"], 0)  # nothing was done, and it still answers

    def test_only_127_0_0_1_is_answered(self):
        """A connection from another computer can't be made in a test. 127.0.0.2 is another address a connection can
        come from, on this computer, without changing the network: the game must answer 127.0.0.1 only."""
        self.session.start()
        feel = (json.dumps({"cmd": "feel", "token": self.session.info()["token"]}) + "\n").encode()
        self.assertIn('"x"', self.send(feel))  # as modot itself connects
        try:
            socket.socket().bind(("127.0.0.2", 0))
        except OSError:
            self.skipTest("this computer has no 127.0.0.2 (macOS has only 127.0.0.1 unless it is set up)")
        self.assertEqual(self.send(feel, source="127.0.0.2"), "")
        self.assertIn('"x"', self.send(feel))  # and whoever was connected stays connected

    def test_the_game_listens_on_127_0_0_1_only(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            try:
                probe.connect(("192.0.2.1", 9))  # sends nothing: only asks which of this computer's addresses leads out
                outside = probe.getsockname()[0]
            except OSError:
                outside = "127.0.0.1"
        if outside.startswith("127.") or outside == "0.0.0.0":
            self.skipTest("this computer has no network address other than 127.0.0.1 to connect to")
        self.session.start()
        feel = (json.dumps({"cmd": "feel", "token": self.session.info()["token"]}) + "\n").encode()
        with self.assertRaises(ConnectionRefusedError):
            self.send(feel, source=outside, to=outside)
        self.assertIn('"x"', self.send(feel))

    @unittest.skipIf(sys.platform == "win32", "Windows keeps sessions in the user's own temp folder, which is private")
    def test_sessions_are_kept_where_nobody_else_can_reach_them(self):
        runtime = Path(self.game.parent / "runtime")
        runtime.mkdir(mode=0o700)
        with mock.patch.dict(os.environ, XDG_RUNTIME_DIR=str(runtime)):
            folder = Session.for_project(self.game).folder
            self.assertEqual(folder.parent, runtime / f"modot-{getpass.getuser()}")
            self.assertEqual(folder.parent.stat().st_mode & 0o777, 0o700)
            folder.parent.rmdir()
            elsewhere = self.game.parent / "elsewhere"
            elsewhere.mkdir()
            for planted in ("link to a folder", "link to nothing", "open to all"):
                with self.subTest(planted):
                    if planted == "open to all":
                        folder.parent.mkdir()
                        os.chmod(folder.parent, 0o777)  # as another user could leave it; tests can't be another user
                    else:
                        folder.parent.symlink_to(elsewhere if planted == "link to a folder" else self.game.parent / "nothing")
                    with self.assertRaisesRegex(ModotError, "Not safe"):
                        Session.for_project(self.game)
                    folder.parent.unlink() if folder.parent.is_symlink() else folder.parent.rmdir()
            self.assertEqual(list(elsewhere.iterdir()), [])

    def test_menus_react_to_moves(self):
        self.session.start()
        events, ticks = parse_moves("tap ui_accept, wait 100ms, tap ui_accept, wait 100ms")
        self.session.ask({"cmd": "play", "events": events, "ticks": ticks})
        self.assertEqual(self.session.ask({"cmd": "feel", "node": "Main"})["pressed"], 2)

    def test_keys_reach_the_actions_they_are_bound_to(self):
        self.session.start()
        events, ticks = parse_moves("hold key:right 1s")
        self.assertEqual(self.session.ask({"cmd": "play", "events": events, "ticks": ticks})["state"]["x"], 120)
        with self.assertRaisesRegex(ModotError, "no key"):
            self.session.ask({"cmd": "play", "ticks": 1, "events": parse_moves("tap key:nokey")[0]})

    def test_the_game_hears_what_is_let_go_when_play_ends(self):
        self.session.start()
        events, _ = parse_moves("hold key:right 2s")
        self.assertEqual(self.session.ask({"cmd": "play", "events": events, "ticks": 30})["state"]["x"], 60)
        self.assertEqual(self.session.ask({"cmd": "feel", "node": "Main"})["keys_let_go"], 1)

    def test_mouse_and_typing(self):
        self.session.start()
        play = lambda moves: self.session.ask({"cmd": "play", "events": parse_moves(moves)[0], "ticks": parse_moves(moves)[1]})
        play("turn 120 -30 100ms")
        self.assertEqual(self.session.ask({"cmd": "feel", "node": "Main"})["turned"], [120, -30])
        play('click Name, type "Hi, you", scroll down 2')
        self.assertEqual(self.session.ask({"cmd": "feel", "node": "Main"})["wheel"], 2)
        self.assertEqual(self.session.ask({"cmd": "feel", "node": "Name"})["text"], "Hi, you")
        play("click 403 403, click Menu")
        self.assertEqual(self.session.ask({"cmd": "feel", "node": "Main"})["pressed"], 2)
        with self.assertRaisesRegex(ModotError, "nothing to point at"):
            play("click Nobody")

    def test_profile_counts_without_drawing(self):
        self.session.start()
        events, ticks = parse_moves("hold right 1s")
        profile = self.session.ask({"cmd": "play", "events": events, "ticks": ticks, "profile": True})["profile"]
        self.assertEqual(set(profile["physics_ms"]), {"avg", "p95", "max"})
        self.assertNotIn("frame_gpu_ms", profile)
        self.assertIn("--draw hidden", profile["note"])
        self.assertGreater(profile["nodes"]["end"], 2)
        self.assertEqual(profile["orphan_nodes"], {"start": 0, "end": 0})
        self.assertIn("ColorRect", profile["most_nodes"])
        self.assertEqual(len(profile["slowest_ticks"]), 3)
        self.assertEqual(self.session.ask({"cmd": "feel"})["x"], 120)  # it played as play does

    def test_a_drifting_stick_cannot_steer(self):
        self.session.start()
        self.session.ask({"cmd": "do", "name": "drift"})
        self.session.ask({"cmd": "play", "ticks": 30})
        self.assertEqual(self.session.ask({"cmd": "feel", "node": "Main"})["lean"], 0)

    def test_stops_when_the_game_is_over(self):
        self.session.start()
        result = self.session.ask({"cmd": "play", "ticks": 5000, "bot": "res://modot/bot.gd"})
        self.assertTrue(result["over"])
        self.assertEqual(result["ticks"], 500)

    def test_a_bot_that_does_not_load_is_named(self):
        (self.game / "broken_bot.gd").write_text("extends RefCounted\nfunc act(state: Dictionary) -> Dictionary\n\treturn {}\n")
        (self.game / "no_act_bot.gd").write_text("extends RefCounted\n")
        self.session.start()
        caught = {}
        for bot in ("res://broken_bot.gd", "res://no_act_bot.gd"):
            with self.assertRaises(ModotError) as caught[bot]:
                self.session.ask({"cmd": "play", "ticks": 30, "bot": bot}, timeout=30)  # it used to wait for ever
        broken = caught["res://broken_bot.gd"].exception
        self.assertIn("res://broken_bot.gd doesn't load", str(broken))
        self.assertTrue(any("broken_bot.gd" in line for line in broken.extra.get("errors", [])), broken.extra)
        self.assertIn("act(state)", str(caught["res://no_act_bot.gd"].exception))
        self.assertEqual(self.session.ask({"cmd": "play", "ticks": 2})["ticks"], 2)  # the game still plays

    def test_eval_says_how_to_reach_the_tree(self):
        """get_tree() in eval failed without a word on what to use, and a scene change left a confusing error."""
        for name in ("menu", "win"):
            (self.game / f"{name}.tscn").write_text(f'[gd_scene format=3]\n\n[node name="{name.title()}" type="Control"]\n')
        self.session.start(scene="res://menu.tscn", code=True)
        with self.assertRaises(ModotError) as caught:
            self.session.ask({"cmd": "eval", "code": 'get_tree().change_scene_to_file("res://win.tscn")'})
        self.assertIn("tree.change_scene_to_file", caught.exception.extra["hint"])
        changed = self.session.ask({"cmd": "eval", "code": 'tree.change_scene_to_file("res://win.tscn")'})
        self.assertNotIn("errors", changed)
        self.assertEqual(changed["state"]["scene"], "res://win.tscn")
    def test_a_bot_on_a_menu_waits_quietly(self):
        """On a menu nothing is in the modot group. The bot used to get null and fail on every tick."""
        (self.game / "menu.tscn").write_text('[gd_scene format=3]\n\n[node name="Menu" type="Control"]\n')
        (self.game / "modot/reader.gd").write_text("extends RefCounted\n\nfunc act(game: Node) -> Dictionary:\n"
                                                    "\treturn {\"ui_right\": \"x\" in game.get_meta(\"keys\")}\n")
        self.session.start(scene="res://menu.tscn")
        result = self.session.ask({"cmd": "play", "ticks": 60, "bot": "res://modot/reader.gd"})
        self.assertNotIn("errors", result)
        self.assertEqual(result["bot_waited"], 60)
        self.assertIn("--scene", result["bot_note"])
        self.assertNotIn("bot_waited", self.session.ask({"cmd": "play", "ticks": 5}))  # without a bot, nothing to say
        report = trial.curve(self.game, ["res://modot/bot.gd"], [1], 120, 60, ["x"], 1, scene="res://menu.tscn")
        self.assertNotIn("errors", report)
        self.assertEqual(report["bot_waited"], {"runs": 1, "most_ticks": 120})
        played = trial.curve(self.game, ["res://modot/bot.gd"], [1], 120, 60, ["x"], 1, scene="res://main.tscn")
        self.assertNotIn("bot_waited", played)
        self.assertEqual(played["bots"]["bot"]["x"], [120, 240])
    def test_sounds_that_played_are_heard(self):
        """Nothing said what played, so a muted bus or a volume of -80 passed every check."""
        wav = ("func wav(seconds: float, loops: bool) -> AudioStreamWAV:\n\tvar stream := AudioStreamWAV.new()\n"
               "\tstream.format = AudioStreamWAV.FORMAT_16_BITS\n\tstream.mix_rate = 22050\n\tvar data := PackedByteArray()\n"
               "\tdata.resize(int(22050 * seconds) * 2)\n\tstream.data = data\n\tif loops:\n"
               "\t\tstream.loop_mode = AudioStreamWAV.LOOP_FORWARD\n\t\tstream.loop_end = int(22050 * seconds)\n\treturn stream\n")
        (self.game / "sounds.gd").write_text(
            "extends Node2D\n\nvar ticks := 0\n\nfunc _ready() -> void:\n\tAudioServer.add_bus(1)\n"
            "\tAudioServer.set_bus_name(1, \"Sfx\")\n\tAudioServer.set_bus_mute(1, true)\n"
            "\tvar music := AudioStreamPlayer.new()\n\tmusic.stream = wav(1.0, true)\n\tmusic.volume_db = -8\n"
            "\tadd_child(music)\n\tmusic.play()\n\n"
            "func _physics_process(_delta: float) -> void:\n\tticks += 1\n\tif ticks == 30:\n\t\tmodot_beep()\n\n"
            "func modot_beep(bus := \"Master\") -> void:\n\tvar beep := AudioStreamPlayer.new()\n"
            "\tbeep.stream = wav(0.2, false)\n\tbeep.bus = bus\n\tadd_child(beep)\n\tbeep.play()\n\n" + wav)
        (self.game / "sounds.tscn").write_text('[gd_scene format=3]\n\n[ext_resource type="Script" path="res://sounds.gd" id="1"]\n\n'
                                               '[node name="Sounds" type="Node2D"]\nscript = ExtResource("1")\n')
        self.session.start(scene="res://sounds.tscn")
        heard = self.session.ask({"cmd": "play", "ticks": 60})["sounds"]
        music = next(s for s in heard if s["looped"])
        self.assertEqual((music["volume_db"], music["bus"], music["already"]), (-8, "Master", True))
        beep = next(s for s in heard if not s["looped"])
        self.assertEqual((beep["bus"], beep["times"]), ("Master", 1))
        self.assertIn(beep["tick"], range(29, 33))
        self.assertNotIn("silent", beep)
        muted = next(s for s in self.session.ask({"cmd": "do", "name": "beep", "args": ["Sfx"]})["sounds"] if s["bus"] == "Sfx")
        self.assertEqual(muted["silent"], "the bus Sfx is muted")
        self.session.stop()

        self.assertNotIn("quiet_sounds", check(self.game))
        (self.game / "quiet.tscn").write_text('[gd_scene format=3]\n\n[node name="Quiet" type="Node"]\n\n'
                                              '[node name="Theme" type="AudioStreamPlayer" parent="."]\nvolume_db = -80.0\n\n'
                                              '[node name="Steps" type="AudioStreamPlayer2D" parent="."]\nbus = &"Footsteps"\n')
        quiet = check(self.game)["quiet_sounds"]
        self.assertIn({"scene": "res://quiet.tscn", "node": "Theme", "silent": "its volume_db is -80.0"}, quiet)
        self.assertIn({"scene": "res://quiet.tscn", "node": "Steps", "no_bus": "there is no bus 'Footsteps', so it plays on Master"}, quiet)

    def test_actions_of_a_scene_started_by_name(self):
        (self.game / "other.gd").write_text("extends Node2D\nvar shots := 0\n\nfunc modot_shot(n: int) -> int:\n\tshots += n\n\treturn shots\n")
        (self.game / "other.tscn").write_text('[gd_scene load_steps=2 format=3]\n[ext_resource type="Script" path="res://other.gd" id="1"]\n'
                                              '[node name="Other" type="Node2D"]\nscript = ExtResource("1")\n')
        self.session.start(scene="res://other.tscn")  # its root isn't in the modot group
        self.assertEqual(self.session.ask({"cmd": "do", "name": "shot", "args": [2]})["result"], 2)
        with self.assertRaises(ModotError) as caught:
            self.session.ask({"cmd": "do", "name": "nope"})
        self.assertEqual(caught.exception.extra["actions"], ["shot"])

    def test_the_games_own_prints(self):
        def modot(*words):
            done = subprocess.run([sys.executable, "-m", "modot", *words, "-p", str(self.game), "--session", "printing"],
                                  capture_output=True, text=True, encoding="utf-8", cwd=GAME.parent.parent, env={**os.environ, "MODOT_DRAW": "off"})
            return json.loads(done.stdout)
        self.addCleanup(modot, "stop")
        self.assertIn("error", modot("log"))  # nothing has run in this session, and log starts nothing
        main = self.game / "main.gd"
        main.write_text(main.read_text(encoding="utf-8").replace("func _ready() -> void:\n", "func _ready() -> void:\n\tprint(\"hello from the game\")\n", 1), encoding="utf-8")
        modot("start")
        said = modot("log", "--lines", "5")
        self.assertIn("hello from the game", said["lines"])
        self.assertLessEqual(len(said["lines"]), 5)
        self.assertTrue(said["running"])
        modot("stop")
        self.assertIn("hello from the game", modot("log")["lines"])  # still there after the game ended
        self.assertFalse(modot("log")["running"])

    def test_script_errors_reach_the_agent(self):
        self.session.start()
        answer = self.session.ask({"cmd": "do", "name": "break"})
        self.assertIn("res://main.gd:", answer["errors"][0])

    def test_unknown_action_and_node(self):
        self.session.start()
        for request in ({"cmd": "play", "ticks": 5, "events": [{"tick": 0, "action": "fly", "down": True}]},
                        {"cmd": "feel", "node": "Nope"}, {"cmd": "do", "name": "nope"}):
            with self.assertRaises(ModotError):
                self.session.ask(request)

    def test_check_finds_a_broken_script(self):
        self.assertTrue(check(self.game)["ok"])
        (self.game / "bad.gd").write_text('extends Node\nvar x: int = "no"\n')
        result = check(self.game)
        self.assertFalse(result["ok"])
        self.assertEqual(result["broken"], ["res://bad.gd"])

    def test_a_project_inside_the_project_is_left_alone(self):
        inner = self.game / "vendor" / "other"  # like a copy of a tool with its own test game
        inner.mkdir(parents=True)
        (inner / "project.godot").write_text("config_version=5\n")
        (inner / "main.tscn").write_text('[gd_scene load_steps=2 format=3]\n[ext_resource type="Script" path="res://missing.gd" id="1"]\n'
                                         '[node name="M" type="Node"]\nscript = ExtResource("1")\n')
        (inner / "bad.gd").write_text('extends Node\nvar x: int = "no"\n')
        result = check(self.game)
        self.assertTrue(result["ok"], result)  # Godot itself skips folders with their own project.godot
        self.assertFalse(any("vendor" in str(f) for f in files(self.game)))

    def test_new_art_is_imported_once(self):
        picture = self.game / "dot.png"
        draw = lambda color: picture.write_bytes(tiny_png(color))
        draw((255, 0, 0))
        self.assertEqual(import_new(self.game), ["dot.png"])
        self.assertEqual(import_new(self.game), [])
        draw((0, 255, 0))
        self.assertEqual(import_new(self.game), ["dot.png"])
        os.utime(picture)  # touched, but the same picture
        self.assertEqual(import_new(self.game), [])

    def test_import_says_what_failed(self):
        chunk = lambda kind, body: struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
        (self.game / "art").mkdir()
        (self.game / "art/good.png").write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0))
                                                + chunk(b"IDAT", zlib.compress((b"\0" + bytes(12)) * 4)) + chunk(b"IEND", b""))
        (self.game / "art/bad.png").write_bytes(bytes(range(7, 200)))
        (self.game / "art/bad.wav").write_bytes(bytes(range(7, 200)))
        (self.game / "art/layers.psd").write_bytes(b"made up")
        (self.game / "notes.txt").write_text("not art")
        result = import_now(self.game)
        self.assertEqual(result["imported"], 1)
        self.assertEqual([f["file"] for f in result["failed"]], ["art/bad.png", "art/bad.wav"])
        self.assertTrue(all(f["error"] for f in result["failed"]))
        self.assertEqual(result["unknown"], ["art/layers.psd"])
        self.assertIs(result["ok"], False)
        again = import_now(self.game)  # the png is not tried again, the wav still can't be imported
        self.assertEqual(again["imported"], 0)
        self.assertEqual([f["file"] for f in again["failed"]], ["art/bad.wav"])
        everything = import_now(self.game, everything=True)
        self.assertEqual(everything["imported"], 0)  # nothing was imported this time
        self.assertEqual(everything["checked"], 3)
        self.assertIn("art/bad.png", [f["file"] for f in everything["failed"]])

    def test_a_missing_blender_is_named(self):
        settings = self.game.parent / "settings"  # Godot's editor settings of this test alone, with no Blender in them
        (self.game / "crate.blend").write_bytes(b"BLENDER-v402 made up")
        with unittest.mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(settings), "APPDATA": str(settings)}):
            result = import_now(self.game)
        self.assertEqual([f["file"] for f in result["failed"]], ["crate.blend"])
        self.assertIn("no Blender is set", result["failed"][0]["error"])

    def test_one_import_command_for_both_jobs(self):
        def modot(*words):
            done = subprocess.run([sys.executable, "-m", "modot", "import", *words, "-p", str(self.game)],
                                  capture_output=True, text=True, encoding="utf-8", cwd=GAME.parent.parent)
            return json.loads(done.stdout)
        (self.game / "dot.png").write_bytes(tiny_png())
        self.assertEqual(modot()["imported"], 1)  # no files: import now, and say how it went
        self.assertIn("res://dot.png", modot("dot.png")["import_settings"])  # files: their settings
        self.assertIn("error", modot("--all", "dot.png"))

    def test_a_broken_game_is_not_started(self):
        folder = self.game.parent / "session"
        refuse_broken(self.game, folder)
        (self.game / "bad.gd").write_text('extends Node\nvar x: int = "no"\n')
        self.assertEqual(refuse_broken(self.game, folder), ["res://bad.gd"])  # nothing loads it: only a warning
        main = self.game / "main.gd"
        main.write_text(main.read_text() + '\nconst BAD = preload("res://bad.gd")\n')
        with self.assertRaises(ModotError) as caught:
            refuse_broken(self.game, folder)
        self.assertIn("res://bad.gd", caught.exception.extra["broken"])

    def test_a_short_name_finds_the_games_own_action(self):
        main = self.game / "main.gd"
        main.write_text(main.read_text().replace("func _ready() -> void:", """func _ready() -> void:
	for one in ["paddle_right", "red_fire", "blue_fire"]:
		InputMap.add_action(one)""", 1))
        self.session.start()
        play = lambda name: self.session.ask({"cmd": "play", "ticks": 3, "events": [{"tick": 0, "action": name, "down": True}]})
        self.assertEqual(play("right")["used"], {"right": "paddle_right"})
        self.assertEqual(play("left")["used"], {"left": "ui_left"})
        self.assertNotIn("used", play("paddle_right"))
        with self.assertRaises(ModotError):
            play("fire")  # two of them: say which

    def test_hooks_are_not_actions_and_arguments_are_counted(self):
        self.session.start()
        for request in ({"name": "state"}, {"name": "break", "args": [1, 2, 3, 4]}):
            with self.assertRaises(ModotError) as caught:
                self.session.ask({"cmd": "do", **request})
        self.assertIn("takes", str(caught.exception))
        with self.assertRaises(ModotError) as caught:
            self.session.ask({"cmd": "do", "name": "nope"})
        self.assertNotIn("state", caught.exception.extra["actions"])

    def test_command_line_says_what_happened(self):
        def modot(*words):
            done = subprocess.run([sys.executable, "-m", "modot", *words, "-p", str(self.game), "--session", "cli"],
                                  capture_output=True, text=True, encoding="utf-8", cwd=GAME.parent.parent, env={**os.environ, "MODOT_DRAW": "off"})
            return json.loads(done.stdout)
        self.addCleanup(modot, "stop")
        settings = self.game / "project.godot"
        settings.write_text(settings.read_text(encoding="utf-8") + "\n; Привет 你好\n", encoding="utf-8")
        self.assertIn("No game was running", modot("feel")["note"])
        self.assertIn("Привет", modot("do", "Привет")["error"])
        self.assertNotIn("note", modot("feel"))
        main = self.game / "main.gd"
        good = main.read_text()
        main.write_text(good + "\nfunc oops(:\n")
        self.assertIn("res://main.gd", modot("start")["broken"])
        self.assertFalse(modot("stop")["stopped"])  # the old version is not left running
        main.write_text(good)
        (self.game / "extra.gd").write_text("extends Node\nfunc oops(:\n")
        self.assertIn("res://extra.gd", modot("start")["broken_elsewhere"])  # the game never loads it
        self.assertIn("started", modot("start", "--anyway"))

    def test_only_what_the_scene_loads_stops_a_start(self):
        (self.game / "helper.gd").write_text("class_name Helper\nextends RefCounted\nfunc oops(:\n")
        (self.game / "loaded.gd").write_text("extends RefCounted\n")
        (self.game / "other.gd").write_text('extends Node2D\nconst LOADED = preload("res://loaded.gd")\n')
        (self.game / "other.tscn").write_text('[gd_scene load_steps=2 format=3]\n[ext_resource type="Script" path="res://other.gd" id="1"]\n'
                                              '[node name="Other" type="Node2D"]\nscript = ExtResource("1")\n')
        folder = self.game.parent / "checks"
        self.assertEqual(ready.refuse_broken(self.game, folder, "res://other.tscn"), ["res://helper.gd"])
        (self.game / "loaded.gd").write_text("extends RefCounted\nfunc use() -> void:\n\tHelper.new()\n")  # by class_name
        with self.assertRaises(ModotError) as caught:
            ready.refuse_broken(self.game, folder, "res://other.tscn")
        self.assertIn("res://helper.gd", caught.exception.extra["broken"])
        (self.game / "loaded.gd").write_text("extends RefCounted\n")
        (self.game / "other.gd").write_text('extends Node2D\nfunc _ready() -> void:\n\tload("res://helper.gd")\n')  # by path
        with self.assertRaises(ModotError):
            ready.refuse_broken(self.game, folder, "res://other.tscn")
        self.assertEqual(ready.refuse_broken(self.game, folder, "main.tscn"), ["res://helper.gd"])

    def test_two_sessions_at_once(self):
        one, two = (Session.for_project(self.game, name) for name in ("one", "two"))
        for session in (one, two):
            self.addCleanup(session.stop)
            session.start()
        one.ask({"cmd": "play", "ticks": 60})
        self.assertEqual([s.ask({"cmd": "feel"})["steps"] for s in (one, two)], [60, 0])
        with self.assertRaises(ModotError):
            Session.for_project(self.game, "../up")

    def test_each_run_has_a_user_folder_of_its_own(self):
        """Runs side by side write the same user:// file and never see each other's, nor what an earlier run left."""
        home = self.game.parent / "home"  # stands in for this computer's own data folder, which no test touches
        home.mkdir()
        godot = find_godot(self.game)  # found first: modot may keep Godot in the data folder that moves
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(home), "APPDATA": str(home), "HOME": str(home),
                                          "MODOT_GODOT": godot}):
            one, two = (Session.for_project(self.game, name) for name in ("one", "two"))
            for session in (one, two):
                self.addCleanup(session.stop)
                session.start(code=True)
            ask = lambda session, code: session.ask({"cmd": "eval", "code": code, "ticks": 60}, timeout=60)["value"]
            write = 'FileAccess.open("user://shared.txt", FileAccess.WRITE).store_string("%s")'
            read = 'FileAccess.get_file_as_string("user://shared.txt")'
            ask(one, write % "one")
            self.assertEqual(ask(two, read), "")
            ask(two, write % "two")
            self.assertEqual(ask(one, read), "one")
            one.start(code=True)  # a new start begins empty too
            self.assertEqual(ask(one, read), "")
            # Tests of the game, two at once, each writing the file the other looks for.
            tests = self.game / "tests"
            tests.mkdir()
            for name in ("a", "b"):
                (tests / f"{name}.gd").write_text(
                    "extends SceneTree\n\nfunc _initialize() -> void:\n"
                    '\tif FileAccess.file_exists("user://shared.txt"):\n\t\tprint("found another run\'s file")\n\t\tquit(1)\n'
                    '\t\treturn\n'
                    f'\tFileAccess.open("user://shared.txt", FileAccess.WRITE).store_string("{name}")\n'
                    "\tawait create_timer(1.0).timeout\n"
                    f'\tquit(0 if FileAccess.get_file_as_string("user://shared.txt") == "{name}" else 1)\n')
            for _ in range(2):
                result = run_tests(self.game, [], 30, 2)
                self.assertTrue(result["ok"], result)
            # A run that keeps the project's own folder, and one that starts from a given one.
            one.start(code=True, user_data="keep")
            ask(one, write % "kept")
            self.assertIn("kept", [p.read_text() for p in home.rglob("shared.txt")])
            seed = self.game.parent / "saved"
            seed.mkdir()
            (seed / "shared.txt").write_text("from the seed")
            two.start(code=True, user_data=str(seed))
            self.assertEqual(ask(two, read), "from the seed")
            ask(two, write % "changed")
            self.assertEqual((seed / "shared.txt").read_text(), "from the seed")
            self.assertTrue(run_tests(self.game, ["a"], 30, 1, user_data="keep")["tests"]["tests/a"]["output"])

    def test_runs_the_games_own_tests(self):
        tests = self.game / "tests"
        tests.mkdir()
        body = "extends SceneTree\n## modot: --word=hello\n\nfunc _initialize() -> void:\n\t"
        (tests / "good.gd").write_text(body + 'print(OS.get_cmdline_user_args())\n\tquit()\n')
        (tests / "bad.gd").write_text(body + 'print("wrong")\n\tquit(1)\n')
        (tests / "stuck.gd").write_text(body + 'var gone: Node = null\n\tgone.queue_free()\n\tquit()\n')
        (tests / "endless.gd").write_text(body + 'pass\n')
        (tests / "helper.gd").write_text("extends RefCounted\n")
        result = run_tests(self.game, [], 8, 2)
        self.assertEqual((result["ok"], result["passed"], result["of"]), (False, 1, 4))
        self.assertIn("--word=hello", result["tests"]["tests/good"]["said"])
        self.assertEqual(result["tests"]["tests/bad"]["exit_code"], 1)
        self.assertIn("res://tests/stuck.gd", result["tests"]["tests/stuck"]["errors"][0])
        self.assertIn("script error", result["tests"]["tests/stuck"]["stopped"])
        self.assertIn("still running", result["tests"]["tests/endless"]["stopped"])
        self.assertTrue(run_tests(self.game, ["good"], 8, 1)["ok"])

    def test_a_test_sets_its_own_time_limit(self):
        tests = self.game / "tests"
        tests.mkdir()
        wait = "extends SceneTree\n%s\nfunc _initialize() -> void:\n\tOS.delay_msec(4000)\n\tquit()\n"
        (tests / "short.gd").write_text(wait % "# modot: limit 2s\n## modot: --word=hello")
        (tests / "long.gd").write_text(wait % "")
        began = time.monotonic()
        result = run_tests(self.game, [], 60, 2)
        short, long = result["tests"]["tests/short"], result["tests"]["tests/long"]
        self.assertIn("still running after 2 seconds", short["stopped"])
        self.assertLess(short["seconds"], 3.5)
        self.assertEqual((short["limit"], long["limit"]), (2, 60))
        self.assertTrue(long["ok"], long)
        self.assertLess(time.monotonic() - began, 30)
        (tests / "short.gd").write_text("extends SceneTree\n# modot: limit 30s\n## modot: --word=hello\n\n"
                                        "func _initialize() -> void:\n\tprint(OS.get_cmdline_user_args())\n\tquit()\n")
        said = run_tests(self.game, ["short"], 60, 1)["tests"]["tests/short"]
        self.assertEqual(said["limit"], 30)
        self.assertNotIn("limit", said["said"])  # the limit is modot's, the other words are the test's
        self.assertIn("--word=hello", said["said"])

    def test_scripts_marked_not_a_test_are_left_out(self):
        tests = self.game / "tests"
        (tests / "repro").mkdir(parents=True)
        (tests / "good.gd").write_text("extends SceneTree\n\nfunc _initialize() -> void:\n\tquit()\n")
        (tests / "repro/crash.gd").write_text("# modot: not a test\nextends SceneTree\n\nfunc _initialize() -> void:\n"
                                              "\tprint(\"ran\")\n\tquit(1)\n")
        result = run_tests(self.game, [], 30, 2)
        self.assertTrue(result["ok"], result)
        self.assertEqual((list(result["tests"]), result["skipped"]), (["tests/good"], ["tests/repro/crash"]))
        named = run_tests(self.game, ["repro/crash.gd"], 30, 1)  # named, it runs
        self.assertIn("ran", named["tests"]["tests/repro/crash"]["output"])

    def test_try_compares_and_leaves_the_project_alone(self):
        before = (self.game / "data/things.json").read_text()
        report = trial.compare(self.game, ["data/things.json:walker.speed*=1.5"], [1, 2], 60,
                               "res://modot/bot.gd", 2)
        self.assertEqual(report["metrics"]["x"]["before"], 120)
        self.assertEqual(report["metrics"]["x"]["after"], 180)
        self.assertEqual((self.game / "data/things.json").read_text(), before)


    def test_curve_shows_each_slice(self):
        report = trial.curve(self.game, ["res://modot/bot.gd"], [1, 2], 600, 120, ["x"], 2)
        self.assertEqual(report["bots"]["bot"]["x"], [240, 480, 720, 960, 1000])
        self.assertEqual(report["bots"]["bot"]["still_playing"], [2, 2, 2, 2, 0])  # both end in the last slice


BOSS = """extends Node2D
signal died
@export var hp := 10
@export var names: Array[String]
@export var spots: Array[Vector2]
@export var scores: Dictionary[String, int]
@export var pals: Array[Node2D]
@export var paths: Array[NodePath]
@export var weapon: Weapon
"""


def tiny_png(color=(255, 0, 0)):
    chunk = lambda kind, body: struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    row = b"\0" + bytes(color) * 4
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(row * 4)) + chunk(b"IEND", b""))


CONTROLS_GAME = """extends Node2D
## Keys, mouse, fingers, eval and the debugger, with known answers.

var ticks := 0
var hp := 10
var clicks := []
var saved := false
var touches := 0
var swiped := Vector2.ZERO
var released := 0


func _ready() -> void:
	add_to_group("modot")
	var key := InputEventKey.new()
	key.physical_keycode = KEY_D
	InputMap.add_action("move_right")
	InputMap.action_add_event("move_right", key)
	var combination := InputEventKey.new()
	combination.keycode = KEY_S
	combination.ctrl_pressed = true
	InputMap.add_action("save")
	InputMap.action_add_event("save", combination)
	$Buy.pressed.connect(func() -> void: clicks.append("buy"))
	if "--tease" in OS.get_cmdline_user_args():
		printraw("debug> ")


func _input(event: InputEvent) -> void:
	if event is InputEventMouseButton and event.pressed:
		clicks.append(event.button_index)
	elif event is InputEventScreenTouch and event.pressed:
		touches += 1
	elif event is InputEventScreenDrag:
		swiped += event.relative


func _physics_process(_delta: float) -> void:
	ticks += 1
	slow_thing()
	$Player.position.x += 4 * Input.get_action_strength("move_right")
	if Input.is_action_just_pressed("save"):
		saved = true
	if Input.is_action_just_released("ui_right") or Input.is_action_just_released("move_right"):
		released += 1
	if $Player.position.x > 420 and ticks % 10 == 0:
		hurt(3)


func slow_thing() -> int:
	var sum := 0
	for i in 3000:
		sum += i
	return sum


func hurt(amount: int) -> void:
	var left := hp - amount
	if left < 0:
		var nobody: Node = null
		nobody.queue_free()
	hp = left


func modot_state() -> Dictionary:
	return {"x": $Player.position.x, "hp": hp, "clicks": clicks, "name": $Name.text, "saved": saved,
		"touches": touches, "swiped": [swiped.x, swiped.y], "released": released}
"""

CONTROLS_SCENE = """[gd_scene load_steps=2 format=3]

[ext_resource type="Script" path="res://main.gd" id="1"]

[node name="Main" type="Node2D"]
script = ExtResource("1")

[node name="Player" type="Node2D" parent="."]
position = Vector2(400, 50)

[node name="Buy" type="Button" parent="."]
offset_left = 100.0
offset_top = 100.0
offset_right = 200.0
offset_bottom = 140.0
text = "Buy it"

[node name="Name" type="LineEdit" parent="."]
unique_name_in_owner = true
offset_left = 100.0
offset_top = 200.0
offset_right = 300.0
offset_bottom = 230.0
"""


class Controls(unittest.TestCase):
    """Keys, mouse, fingers, eval and the debugger, through the whole command as an agent runs it."""

    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.game = Path(temp.name) / "controls"
        cls.game.mkdir()
        (cls.game / "project.godot").write_text('config_version=5\n\n[application]\n\nconfig/name="controls"\n'
                                                'run/main_scene="res://main.tscn"\n')
        (cls.game / "main.gd").write_text(CONTROLS_GAME)
        (cls.game / "main.tscn").write_text(CONTROLS_SCENE)

    def run_modot(self, *args, code="1"):
        printed = io.StringIO()
        printed.reconfigure = lambda **_: None
        with mock.patch("sys.stdout", printed), mock.patch("sys.argv", ["modot", *args, "-p", str(self.game)]), \
                mock.patch.dict(os.environ, MODOT_DRAW="off", MODOT_SESSION="controls", MODOT_ALLOW_EVAL=code), \
                self.assertRaises(SystemExit) as ended:
            main()
        return json.loads(printed.getvalue()), ended.exception.code

    def start(self):
        self.assertEqual(self.run_modot("start")[1], 0)
        self.addCleanup(self.run_modot, "stop")

    def test_code_runs_only_when_switched_on(self):
        answer, _ = self.run_modot("start", code="")
        self.addCleanup(self.run_modot, "stop")
        self.assertNotIn("eval", answer)
        for command in (["eval", "game.hp = 0"], ["play", "wait 0.1s", "--until", "game.hp == 10"],
                        ["debug", "wait 0.1s"], ["debug", "wait 0.1s", "--slowest"]):
            with self.subTest(command[0]):
                answer, status = self.run_modot(*command, code="")
                self.assertEqual(status, 1)
                self.assertIn("switched on", answer["error"])
        self.assertEqual(self.run_modot("feel", code="")[0]["hp"], 10)  # nothing ran
        # The game refuses too, not only modot's own commands.
        session = Session(self.game, Path(self.game.parent / "under-debugger"))
        debugger = Debugger(0)
        try:
            with self.assertRaises(ModotError) as refused:
                session.start(debugger=debugger)
        finally:
            session.stop()
            debugger.close()
        self.assertIn("MODOT_ALLOW_EVAL=1", json.dumps(refused.exception.extra))
        answer, _ = self.run_modot("start", "--allow-eval", code="")
        self.assertEqual(answer["eval"], "code execution is on for this session")
        self.assertEqual(self.run_modot("eval", "game.hp", code="")[0]["value"], 10)

    def changed(self, moves, *options):
        answer, code = self.run_modot("play", moves, *options)
        self.assertEqual(code, 0, answer)
        return answer["changed"]

    def value(self, code, *options):
        answer, status = self.run_modot("eval", code, *options)
        self.assertEqual((status, answer.get("errors")), (0, None), answer)
        return answer["value"]

    def test_keys_strength_and_combinations(self):
        self.start()
        self.assertEqual(self.changed("hold key:d 0.2s")["x"], [400, 448])
        self.assertEqual(self.changed("hold right@0.5 0.2s")["x"], [448, 472])  # right finds move_right
        self.assertEqual(self.changed("key ctrl+s")["saved"], [False, True])
        self.assertEqual(self.changed('click Name, type "a", key shift+1, key shift+a, tap key:space')["name"], ["", "a!A "])

    def test_no_play_starts_with_an_action_just_released(self):
        self.start()
        for _ in range(2):
            self.assertNotIn("released", self.changed("wait 0.1s"))
        self.assertEqual(self.changed("hold key:d 0.1s, wait 0.1s")["released"], [0, 1])  # and it does hear one

    def test_fingers(self):
        self.start()
        changed = self.changed("touch Buy, swipe 100 300 to 300 350 0.5s")
        self.assertEqual(changed["touches"], [0, 2])
        self.assertEqual([round(changed[f"swiped[{i}]"][1], 3) for i in (0, 1)], [200, 50])
        self.assertEqual(changed["clicks[1]"], [None, "buy"])  # Godot makes a mouse of the finger, as on a phone

    def test_until_counts_on_the_last_tick_too(self):
        self.start()
        answer, _ = self.run_modot("play", "hold key:d 5s", "--until", "$Player.position.x >= 420")
        self.assertEqual((answer["until"], answer["ticks"], answer["changed"]["x"]), (True, 5, [400, 420]))
        answer, _ = self.run_modot("play", "wait 0.1s", "--until", "game.ticks >= 11")  # 5 ticks before, 6 now
        self.assertEqual((answer["ticks"], answer["until"]), (6, True))
        answer, _ = self.run_modot("play", "wait 0.1s", "--until", "game.ticks > 1000")
        self.assertIs(answer["until"], False)
        answer, code = self.run_modot("play", "--until", "this is not code")
        self.assertEqual(code, 1)
        self.assertIn("Parse Error", answer["errors"][0])

    def test_eval_reads_changes_and_prints(self):
        self.start()
        self.assertEqual(self.run_modot("eval", "$Player.position.x = 50")[0]["changed"]["x"], [400, 50])
        self.assertEqual(self.value("var n := 0\nfor c in scene.get_children():\n\tn += 1\nn"), 3)
        self.assertEqual(self.run_modot("eval", 'print("hp ", game.hp)')[0]["printed"], "hp 10")
        self.assertEqual(self.value("7 % 4"), 3)
        self.assertEqual(self.value("$Player")["type"], "Node2D")
        answer, code = self.run_modot("eval", "this is not code")
        self.assertEqual(code, 1)
        self.assertIn("Parse Error", answer["errors"][0])

    def test_eval_takes_what_gdscript_takes(self):
        self.start()
        self.assertEqual(self.value('"costs $5, or 5%"'), "costs $5, or 5%")
        self.assertIs(self.value("not %Name.editable"), False)
        self.assertEqual(self.value("if %Name.editable:\n    pass\nreturn %Name.get_class()"), "LineEdit")
        self.assertEqual(self.value("var n := 0\nfor c in scene.get_children():\n    n += 1\nn"), 3)
        self.assertEqual(self.value("1 + 1  # two\n# and nothing more"), 2)
        self.assertEqual(self.value("[\n    1,\n    2]"), "[1, 2]")
        self.assertIsNone(self.value("OS.delay_msec(1)"))
        self.assertEqual(self.value('$"Buy".text'), "Buy it")

    def test_eval_answers_in_json(self):
        """JSON has no infinity. Python would print Infinity, which other programs refuse."""
        self.start()
        printed = io.StringIO()
        printed.reconfigure = lambda **_: None
        with mock.patch("sys.stdout", printed), mock.patch.dict(os.environ, MODOT_DRAW="off", MODOT_SESSION="controls", MODOT_ALLOW_EVAL="1"), \
                mock.patch("sys.argv", ["modot", "eval", "game.swiped = Vector2(INF, 0)\nINF", "-p", str(self.game)]), \
                self.assertRaises(SystemExit):
            main()
        answer = json.loads(printed.getvalue(), parse_constant=self.fail)
        self.assertEqual((answer["value"], answer["changed"]["swiped[0]"]), ("inf", [0, "inf"]))
        self.assertEqual(self.value("Vector2(-INF, 1)"), ["-inf", 1])
        self.assertEqual(self.value("NAN"), "nan")  # Godot would make it null

    def test_endless_code_ends_the_game(self):
        self.start()
        session = Session.for_project(find_project(self.game), "controls")
        pid = session.info()["pid"]
        began = time.monotonic()
        answer, status = self.run_modot("eval", "while true: pass", "--limit", "1s")
        self.assertEqual(status, 1)
        self.assertIn("the game was ended", answer["error"])
        self.assertLess(time.monotonic() - began, 30)
        self.assertTrue(gone(pid, 0))  # the process itself, not only its answers
        self.assertFalse(session.info_file.exists())
        self.assertEqual(self.run_modot("stop")[0], {"stopped": False})
        self.assertEqual(self.run_modot("eval", "1 + 1")[0]["value"], 2)  # a new game takes its place

    def test_eval_always_answers(self):
        self.start()
        session = Session.for_project(find_project(self.game), "controls")  # as modot finds it: /var is /private/var on a Mac
        ask = lambda code, ticks=600: session.ask({"cmd": "eval", "code": code, "ticks": ticks}, timeout=60)
        right = session.info()["token"]
        for wrong in ("0" * 32, right[:-1] + ("1" if right[-1] == "0" else "0"), right + "0"):
            self.assertEqual(session._send({**session.info(), "token": wrong},
                                           {"cmd": "eval", "code": "game.hp = 0", "ticks": 60}, timeout=10), "")
        self.assertEqual(ask("game.hp")["value"], 10)  # refused before it ran
        self.assertEqual(ask("var gone = Node.new()\ngone.free()\ngone")["value"], "a freed object")
        with self.assertRaisesRegex(ModotError, "still waited after 60 ticks"):
            ask("await tree.create_timer(3600).timeout", 60)
        self.assertEqual(ask("await tree.create_timer(0.5).timeout\n7")["value"], 7)
        # While code waits, the game doesn't spin as fast as it can: frames come at most every 2 ms.
        frames = ask("var start = Time.get_ticks_msec()\nvar frames = 0\n"
                     "while Time.get_ticks_msec() - start < 300:\n\tawait tree.process_frame\n\tframes += 1\nframes", 10 ** 6)["value"]
        self.assertLess(frames, 200)
        self.assertEqual(session.ask({"cmd": "feel"})["hp"], 10)

    def test_debug_stops_at_errors_and_lines(self):
        stop = self.run_modot("debug", "hold key:d 2s")[0]["stops"][0]
        self.assertIn("null", stop["why"])
        self.assertEqual((stop["locals"]["amount"], stop["locals"]["left"]), ("3", "-2"))
        self.assertIn("_physics_process", stop["called_by"][1])
        line = 1 + CONTROLS_GAME.split("\n").index("\thp = left")
        stops = self.run_modot("debug", "hold key:d 2s", "--at", f"./main.gd:{line}", "--stops", "2", "--watch", "left * 2",
                               "--members")[0]["stops"]
        self.assertEqual([s["watch"]["left * 2"] for s in stops], ["14", "8"])
        self.assertEqual([s["members"]["hp"] for s in stops], ["10", "7"])

    def test_debug_names_the_slowest_functions(self):
        answer = self.run_modot("debug", "wait 0.5s", "--slowest", "3")[0]
        self.assertRegex(answer["slowest"][0]["function"], r"^res://main.gd:\d+ slow_thing$")
        self.assertEqual((answer["slowest"][0]["calls"], answer["ticks"]), (30, 30))
        self.assertLessEqual(len(answer["slowest"]), 3)
        self.assertFalse(any("modot/" in f["function"] for f in answer["slowest"]))

    def test_debug_is_not_fooled_by_what_the_game_prints(self):
        answer, code = self.run_modot("debug", "wait 0.5s", "--arg=--tease")
        self.assertEqual((code, answer["stops"], answer["ticks"]), (0, [], 30))
        self.assertIn("without stopping", answer["note"])
        stop = self.run_modot("debug", "hold key:d 2s", "--arg=--tease")[0]["stops"][0]
        self.assertIn("null", stop["why"])
        self.assertEqual(stop["locals"]["amount"], "3")


def read_png(path):
    """Returns (width, height, pixel function) for the plain RGB or RGBA files Godot writes."""
    data = Path(path).read_bytes()
    spot, packed = 8, b""
    while spot < len(data):
        length, kind = struct.unpack(">I4s", data[spot:spot + 8])
        body = data[spot + 8:spot + 8 + length]
        if kind == b"IHDR":
            width, height, _, color = struct.unpack(">IIBB", body[:10])
        elif kind == b"IDAT":
            packed += body
        spot += length + 12
    size = {2: 3, 6: 4}[color]
    raw, stride, rows, above = zlib.decompress(packed), width * size, [], bytes(width * size)
    for y in range(height):
        start = y * (stride + 1)
        rule, row = raw[start], bytearray(raw[start + 1:start + 1 + stride])
        for x in range(stride):
            left, up = row[x - size] if x >= size else 0, above[x]
            corner = above[x - size] if x >= size else 0
            guess = left + up - corner
            near = min((left, up, corner), key=lambda v: abs(guess - v))
            row[x] = (row[x] + (0, left, up, (left + up) // 2, near)[rule]) & 255
        rows.append(row)
        above = row
    return width, height, lambda x, y: tuple(rows[y][x * size:x * size + 3])


class EngineFromRelease(unittest.TestCase):
    """engine/released.py takes a finished part from the last release only when that is safe, else says compile."""

    def setUp(self):
        import importlib.util
        import tarfile
        spec = importlib.util.spec_from_file_location("released", Path(__file__).parent.parent / "engine/released.py")
        self.released = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.released)
        packed = io.BytesIO()
        with tarfile.open(fileobj=packed, mode="w:gz") as archive:
            for name, data in (("modot-player", b"program"), ("GODOT_LICENSE.txt", b"l"), ("GODOT_COPYRIGHT.txt", b"c"),
                               ("modot-importer", b"other")):
                info = tarfile.TarInfo(f"modot-standalone-linux-x86_64/engine/{name}")
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        self.archive = packed.getvalue()
        self.sums = f"{hashlib.sha256(self.archive).hexdigest()}  modot-standalone-linux-x86_64.tar.gz\n"
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name) / "out"

    def take(self, archive=None, sums=None, assets=("modot-standalone-linux-x86_64.tar.gz", "SHA256SUMS.txt"),
             changed=None):
        files = {"SHA256SUMS.txt": (sums or self.sums).encode(), "modot-standalone-linux-x86_64.tar.gz": archive or self.archive}
        release = {"tag_name": "v9.9.9", "assets": [{"name": n, "browser_download_url": f"https://example.invalid/{n}"}
                                                     for n in assets]}

        def fetch(url, token=None):
            if url.endswith("/releases/latest"):
                return json.dumps(release).encode()
            return files[url.rsplit("/", 1)[1]]

        # The attestation stands for what the engine workflow made: the real archive, and nothing else.
        made = hashlib.sha256(self.archive).hexdigest()
        attest = lambda data, name, tag: None if hashlib.sha256(data).hexdigest() == made else "no valid attestation"
        with mock.patch.object(self.released, "fetch", fetch), \
                mock.patch.object(self.released, "unchanged_since", lambda tag, what: changed), \
                mock.patch.object(self.released, "attested", attest):
            return self.released.take("player", "linux-x86_64", self.out, "someone/modot", None)

    def test_the_attestation_is_pinned(self):
        """gh is asked about this repository's engine workflow and the release's tag, on GitHub's own runners."""
        with mock.patch.object(self.released.shutil, "which", lambda name: "/usr/bin/gh"), \
                mock.patch.object(self.released.subprocess, "run") as run:
            run.return_value = subprocess.CompletedProcess([], 1, "", "no attestations found")
            self.assertIn("no attestations found", self.released.attested(b"data", "x.zip", "v9.9.9"))
        command = run.call_args[0][0]
        for pinned in (["--repo", "deucebucket/modot"], ["--source-ref", "refs/tags/v9.9.9"],
                       ["--signer-workflow", "deucebucket/modot/.github/workflows/engine.yml"]):
            self.assertEqual(command[command.index(pinned[0]):command.index(pinned[0]) + 2], pinned)
        self.assertIn("--deny-self-hosted-runners", command)
        with mock.patch.object(self.released.shutil, "which", lambda name: None):
            self.assertIn("gh is not installed", self.released.attested(b"data", "x.zip", "v9.9.9"))

    def test_an_unchanged_part_is_taken_and_checked(self):
        taken, how = self.take()
        self.assertTrue(taken, how)
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["GODOT_COPYRIGHT.txt", "GODOT_LICENSE.txt", "modot-player"])
        self.assertEqual((self.out / "modot-player").read_bytes(), b"program")

    def test_anything_doubtful_means_compile(self):
        cases = {
            "changed since v9.9.9": dict(changed=["engine/player.txt"]),
            "doesn't match its checksum": dict(archive=self.archive + b"x"),
            "has no modot-standalone": dict(assets=("SHA256SUMS.txt",)),
            "has no SHA256SUMS.txt": dict(assets=("modot-standalone-linux-x86_64.tar.gz",)),
            "doesn't list": dict(sums="0" * 64 + "  something-else.zip\n"),
        }
        # Swapped, with SHA256SUMS.txt changed to match: whoever can change a release's files can do both.
        swapped = self.archive[:-1] + bytes([self.archive[-1] ^ 1])
        cases["no valid attestation"] = dict(archive=swapped,
                                             sums=f"{hashlib.sha256(swapped).hexdigest()}  modot-standalone-linux-x86_64.tar.gz\n")
        for why, case in cases.items():
            with self.subTest(why):
                taken, how = self.take(**case)
                self.assertFalse(taken)
                self.assertIn(why, how)
                self.assertFalse(self.out.exists())


class EveryTestClass(unittest.TestCase):
    """Every test class runs on every system: in a step of test.yml that names it, in its last step, or in
    tools/test_classes.py's SKIP with the reason."""

    def setUp(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("test_classes", Path(__file__).parent.parent / "tools/test_classes.py")
        self.tc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.tc)

    def test_this_repository_has_no_class_left_out(self):
        here = Path(__file__).parent.parent
        classes = self.tc.test_classes((here / "tests/test_modot.py").read_text(encoding="utf-8"))
        workflow = (here / ".github/workflows/test.yml").read_text(encoding="utf-8")
        named = self.tc.named_in_steps(workflow)
        self.assertEqual(self.tc.problems(classes, named, self.tc.SKIP), [])
        self.assertIn(type(self).__name__, classes)
        self.assertTrue("python tools/test_classes.py" in workflow, "test.yml has no step for every other test class")
        self.assertEqual(sorted(named + self.tc.rest(classes, named, self.tc.SKIP) + list(self.tc.SKIP)),
                         sorted(classes))

    def test_a_new_class_runs_in_the_last_step(self):
        source = "import unittest\nclass Old(unittest.TestCase): pass\nclass New(unittest.TestCase): pass\nclass Helper: pass\n"
        workflow = "jobs:\n  test:\n    steps:\n      - run: python -m unittest tests.test_modot.Old\n  trimmed:\n" \
                   "      - run: python -m unittest tests.test_modot.Other\n"
        classes = self.tc.test_classes(source)
        self.assertEqual(classes, ["Old", "New"])
        self.assertEqual(self.tc.named_in_steps(workflow), ["Old"])  # only the four-system job counts
        self.assertEqual(self.tc.rest(classes, ["Old"], {}), ["New"])
        self.assertEqual(self.tc.rest(classes, ["Old"], {"New": "needs a robot arm"}), [])

    def test_a_list_that_drifted_is_refused(self):
        classes = ["Old", "New"]
        self.assertEqual(self.tc.problems(classes, ["Old", "New"], {}), [])
        for named, skip, said in ((["Gone"], {}, "test.yml names Gone"),
                                  ([], {"Gone": "why"}, "SKIP names Gone"),
                                  (["Old", "Old"], {}, "Old in more than one step"),
                                  (["Old"], {"Old": "why"}, "Old is in SKIP and in a step"),
                                  ([], {"New": " "}, "New without a reason")):
            found = self.tc.problems(classes, named, skip)
            self.assertEqual(len(found), 1, found)
            self.assertIn(said, found[0])


class TextOnlyPushes(unittest.TestCase):
    """A push to a pull request that only adds text to code an earlier run passed starts nothing heavy in CI;
    every doubt runs everything."""

    def setUp(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("ci_changes", Path(__file__).parent.parent / "tools/ci_changes.py")
        self.ci = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.ci)
        self.asked = []
        # The made-up history: run 1 tested commit "a" on Linux and passed; this push is "c".
        self.runs = [self.made_up_run(1, "a")]
        self.jobs = {1: self.linux()}
        self.files("README.md")

    @staticmethod
    def made_up_run(number, sha, conclusion="success", status="completed"):
        return {"id": number, "head_sha": sha * 40, "status": status, "conclusion": conclusion}

    @staticmethod
    def linux(conclusion="success"):
        return [{"name": "changes", "conclusion": "success"}, {"name": "Linux", "conclusion": conclusion},
                {"name": "Linux, trimmed Godot", "conclusion": conclusion}]

    def api(self, path):
        self.asked.append(path)
        if "/actions/workflows/" in path:
            return {"workflow_runs": self.runs}
        if path.endswith("/jobs?per_page=100"):
            return {"jobs": self.jobs[int(path.split("/runs/")[1].split("/")[0])]}
        if "/compare/" in path:
            if isinstance(self.compare, Exception):
                raise self.compare
            return self.compare
        raise AssertionError(path)

    def decide(self, workflow="test", event_name="pull_request", action="synchronize", labels=()):
        event = {"action": action, "repository": {"full_name": "someone/game"},
                 "pull_request": {"head": {"sha": "c" * 40, "ref": "a-branch"},
                                  "labels": [{"name": name} for name in labels]}}
        return self.ci.decide(event_name, event, self.api, workflow, run_id=99)

    def files(self, *names, **renamed):
        self.compare = {"status": "ahead", "behind_by": 0,
                        "files": [{"filename": name} for name in names] +
                                 [{"filename": new, "previous_filename": old} for new, old in renamed.items()]}

    def test_only_text_since_a_passed_run_skips_the_heavy_jobs(self):
        self.files("README.md", "engine/README.md", "docs/reference.md")
        heavy, why = self.decide()
        self.assertFalse(heavy, why)
        self.assertIn("only text changed since aaaaaaa, which run 1 tested and passed", why)
        self.assertTrue(self.asked[-1].endswith("compare/" + "a" * 40 + "..." + "c" * 40), self.asked[-1])
        self.files("engine/measure.py", "CHANGELOG.md")
        self.assertFalse(self.decide("engine")[0])

    def test_code_runs_everything(self):
        self.files("README.md", "modot/cli.py")
        heavy, why = self.decide()
        self.assertTrue(heavy)
        self.assertIn("modot/cli.py", why)
        for names in (["engine/player3d.txt"], ["install.sh"], [], ["README.md"] * 300):
            self.files(*names)
            self.assertTrue(self.decide()[0], names)
        self.files("engine/measure.py")
        self.assertTrue(self.decide("test")[0])  # only the engine workflow leaves it out

    def test_a_file_moved_out_of_the_code_is_a_change_to_the_code(self):
        self.files(**{"docs/old_cli.md": "modot/cli.py"})
        heavy, why = self.decide()
        self.assertTrue(heavy)
        self.assertIn("modot/cli.py", why)

    def test_a_force_push_runs_everything(self):
        for status, behind in (("diverged", 2), ("behind", 1), ("identical", 0), ("ahead", 1), ("strange", 0)):
            self.compare = {"status": status, "behind_by": behind, "files": [{"filename": "README.md"}]}
            heavy, why = self.decide()
            self.assertTrue(heavy, status)
            self.assertIn("a force push", why)

    def test_the_passed_run_is_checked_not_assumed(self):
        self.runs = [self.made_up_run(1, "a", "failure")]
        self.assertTrue(self.decide()[0])
        self.runs = [self.made_up_run(1, "a", status="in_progress", conclusion=None)]
        self.assertTrue(self.decide()[0])  # nothing finished to compare with
        self.runs = []
        self.assertTrue(self.decide()[0])
        # a text-only run of its own, and a cancelled one, are passed over, back to the run that tested the code
        self.runs = [self.made_up_run(3, "b"), self.made_up_run(2, "z", "cancelled"), self.made_up_run(1, "a")]
        self.jobs = {3: [{"name": "changes", "conclusion": "success"}, {"name": "Linux", "conclusion": "skipped"}],
                     1: self.linux()}
        heavy, why = self.decide()
        self.assertFalse(heavy, why)
        self.assertIn("which run 1 tested", why)
        # this run, and a newer one, are not what this push is compared with
        self.runs = [self.made_up_run(120, "d"), self.made_up_run(99, "c")] + self.runs
        self.assertIn("which run 1 tested", self.decide()[1])
        # once the pull request is ready, a run on Linux alone isn't enough
        self.assertTrue(self.decide(labels=["ready"])[0])
        self.jobs[1] += [{"name": "Windows", "conclusion": "success"}, {"name": "macOS", "conclusion": "success"}]
        self.assertFalse(self.decide(labels=["ready"])[0])
        # nor is a run with a failed job in it
        self.jobs[1][1]["conclusion"] = "failure"
        self.assertTrue(self.decide()[0])
        # nor runs that are all text-only ones, as far back as it looks
        self.runs = [self.made_up_run(n, "b") for n in range(100, 100 + self.ci.LOOK_BACK + 5)] + [self.made_up_run(1, "a")]
        self.jobs = {n: self.jobs[3] for n in range(100, 100 + self.ci.LOOK_BACK + 5)}
        heavy, why = self.decide()
        self.assertTrue(heavy)
        self.assertIn("no passed run", why)

    def test_every_doubt_runs_everything(self):
        self.compare = OSError("HTTP 502")
        heavy, why = self.decide()
        self.assertTrue(heavy)
        self.assertIn("couldn't tell", why)
        self.compare = {"status": "ahead", "behind_by": 0}  # no files listed
        self.assertTrue(self.decide()[0])
        self.files("README.md")
        self.runs = [{"id": 1}]  # fields missing
        self.assertTrue(self.decide()[0])

    def test_every_other_event_runs_everything(self):
        for event_name, action in (("pull_request", "opened"), ("pull_request", "labeled"), ("pull_request", "reopened"),
                                   ("pull_request", "ready_for_review"), ("workflow_dispatch", None), ("push", None)):
            heavy, why = self.decide(event_name=event_name, action=action)
            self.assertTrue(heavy, (event_name, action))
            self.assertIn("everything runs", why)
        self.assertEqual(self.asked, [])


class Docs(unittest.TestCase):
    def test_says_what_standalone_modot_lacks(self):
        """It plays 3D games too, with its 3D player. XR and the editor are left out of both."""
        from modot import doc as docs
        with mock.patch.object(docs, "engine_folder", lambda: Path("engine")):
            self.assertNotIn("note", doc(["Node3D"]))
            self.assertNotIn("note", doc(["CSGBox3D"]))
            self.assertIn("note", doc(["XRCamera3D"]))
            self.assertIn("note", doc(["EditorPlugin"]))

    def test_looking_things_up(self):
        self.assertIn("start(time_sec: float = -1) -> void", doc(["Timer.start"])["found"][0]["is"])
        self.assertEqual(doc(["characterbody2d.position"])["found"][0]["in"], "Node2D")
        self.assertIn("Supported types: int, float", doc(["lerp"])["found"][0]["about"])
        self.assertEqual(doc(["@export"])["found"][0]["kind"], "annotation")
        self.assertEqual(len(doc(["Timer.TimerProcessCallback"])["found"][0]["values"]), 2)
        self.assertIn("signals", doc(["Timer"]))
        self.assertIn("from Node", doc(["Timer"], everything=True))
        with self.assertRaises(ModotError) as caught:
            doc(["Timer.strat"])
        self.assertIn("start", caught.exception.extra["alike"])

    def test_searching(self):
        names = lambda words: [hit["name"] for hit in doc(words.split())["search"]]
        self.assertEqual(names("move and slide")[0], "CharacterBody2D.move_and_slide")
        self.assertIn("StyleBoxFlat.corner_radius_top_left", names("rounded corners"))

    def test_a_release_gathers_the_changelog_files(self):
        """Pull requests add changelog.d/<number>.md instead of editing CHANGELOG.md, so they don't conflict there."""
        import importlib.util
        spec = importlib.util.spec_from_file_location("gather", Path(__file__).parent.parent / "tools/gather_changelog.py")
        gather = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gather)
        here = Path(__file__).parent.parent
        for number, path, text in gather.entries(here / "changelog.d"):  # the files waiting in this repository
            self.assertTrue(text.startswith("- "), path)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "changelog.d").mkdir()
            (root / "CHANGELOG.md").write_text("# Changelog\n\nIntro.\n\n## 0.5.0\n\n- Old.\n")
            (root / "changelog.d/README.md").write_text("How.\n")
            (root / "changelog.d/140.md").write_text("- **Later:** two\n  lines.\n")
            (root / "changelog.d/99.md").write_text("- **Earlier.**\n")
            self.assertEqual(gather.gather("0.6.0", root), [99, 140])
            self.assertEqual((root / "CHANGELOG.md").read_text(),
                             "# Changelog\n\nIntro.\n\n## 0.6.0\n\n- **Earlier.**\n- **Later:** two\n  lines.\n\n"
                             "## 0.5.0\n\n- Old.\n")
            self.assertEqual(sorted(p.name for p in (root / "changelog.d").iterdir()), ["README.md"])
            with self.assertRaises(SystemExit):
                gather.gather("0.6.1", root)  # nothing left to release
            (root / "changelog.d/fix.md").write_text("- A fix.\n")
            with self.assertRaises(SystemExit):
                gather.gather("0.6.1", root)  # not named after a pull request



class Making(unittest.TestCase):
    """New projects, and changes to scenes, resources, settings and files."""

    @classmethod
    def setUpClass(cls):
        cls.kept = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.kept.cleanup)
        make.new(Path(cls.kept.name) / "fresh", "Fresh")

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.game = Path(temp.name) / "game"
        shutil.copytree(Path(self.kept.name) / "fresh", self.game)

    def edit(self, *steps, file="main.tscn"):
        return make.edit(self.game, file, steps, False)

    def nodes(self, file="main.tscn"):
        return {n["node"]: n for n in self.edit(file=file)["nodes"]}

    def test_a_new_project_plays(self):
        session = Session(self.game, self.game.parent / "session")
        self.addCleanup(session.stop)
        self.assertTrue(check(self.game)["ok"])
        session.start()
        events, ticks = parse_moves("hold right 1s")
        self.assertAlmostEqual(session.ask({"cmd": "play", "events": events, "ticks": ticks})["state"]["player_x"], 500, 1)
        self.assertEqual(session.ask({"cmd": "play", "ticks": 120, "bot": "res://modot/bot.gd"})["state"]["player_x"] // 1, 600)
        with self.assertRaises(ModotError):
            make.new(self.game, None)  # not empty

    def test_building_up_a_scene(self):
        self.edit("add Node2D Arm in Player", "move Player/Body in Player/Arm", "copy Player Twin", "set Twin.position.x = 500",
                  "group Twin enemies", "add Label Score", "set Score.text = Hello there", "set Score.horizontal_alignment = Center",
                  "add Timer Clock", "set Clock.process_callback = Timer.TIMER_PROCESS_PHYSICS", "unique Clock",
                  "connect Clock.timeout -> Player.queue_free")
        nodes = self.nodes()
        self.assertEqual(nodes["Twin"]["set"]["position"], "Vector2(500, 300)")
        self.assertEqual(nodes["Twin"]["groups"], ["enemies"])
        self.assertIn("Twin/Arm/Body", nodes)
        self.assertEqual(nodes["Score"]["set"], {"text": "Hello there", "horizontal_alignment": 1})
        self.assertEqual(self.edit()["connected"], ["Clock.timeout -> Player.queue_free"])
        self.assertTrue(check(self.game)["ok"])

    def test_nothing_is_saved_when_a_step_fails(self):
        before = (self.game / "main.tscn").read_text()
        for step, hint in (("set Player.positon = Vector2(1, 2)", "alike"), ("set Player.position = 5", "wants Vector2"),
                           ("remove Nope", "nodes"), ("add Sprit2D X", "Sprite2D"), ("paint Player red", "examples"),
                           ("connect Player.nope -> .queue_free", "signals"), ("call Player.set_velocity(1, 2, 3)", "arguments"),
                           ("set Player.script = res://nope.gd", "nope.gd")):
            with self.assertRaises(ModotError) as caught:
                self.edit("group Player heroes", step)
            self.assertIn(hint, str(caught.exception) + json.dumps(caught.exception.extra), step)
        self.assertEqual((self.game / "main.tscn").read_text(), before)

    def test_scenes_inside_scenes_and_paths_that_follow(self):
        self.edit("new Node2D Enemy", "add Sprite2D Look", file="enemy.tscn")
        self.edit("add res://enemy.tscn Foe", "add RemoteTransform2D Leash", "set Leash.remote_path = ../Player", "rename Player Hero")
        nodes = self.nodes()
        self.assertEqual(nodes["Foe"]["scene"], "res://enemy.tscn")
        self.assertNotIn("Foe/Look", nodes)  # still an instance, not a copy
        self.assertEqual(nodes["Leash"]["set"]["remote_path"], 'NodePath("../Hero")')
        with self.assertRaises(ModotError):
            self.edit("remove Foe/Look")

    def test_resources(self):
        result = self.edit("new SpriteFrames", 'call .add_animation("run")', 'call .set_animation_speed("run", 12.0)',
                           "call .get_animation_names()", file="run.tres")
        self.assertEqual(result["results"], ['PackedStringArray("default", "run")'])
        self.edit("add AnimatedSprite2D Runner", "set Runner.sprite_frames = res://run.tres")
        with self.assertRaises(ModotError) as caught:
            self.edit('call Runner.sprite_frames.add_animation("jump")')
        self.assertIn("run.tres", str(caught.exception))  # it would not have been saved

    def test_sheets_tiles_and_sound(self):
        (self.game / "sheet.png").write_bytes(tiny_png())  # 4 x 4 pixels
        import_new(self.game)
        self.edit("new SpriteFrames", "frames run from res://sheet.png 2x2 at 12", "frames hit from res://sheet.png 2x2 only 1-2 once",
                  file="hero.tres")
        frames = {a["name"]: a for a in self.edit(file="hero.tres")["set"]["animations"]}
        self.assertEqual({n: (len(a["frames"]), a["speed"]) for n, a in frames.items()}, {'&"run"': (4, 12), '&"hit"': (2, 10)})
        self.edit("new TileSet", "tiles res://sheet.png 2x2 solid", file="walls.tres")
        self.edit("add TileMapLayer Map", "set Map.tile_set = res://walls.tres", "paint Map 0,300 to 400,302 with 1,1",
                  "paint Map 0,300 with nothing", "set Map.position = Vector2(0, 0)", "add RigidBody2D Ball",
                  "set Ball.position = Vector2(100, 500)", "add CollisionShape2D Round in Ball", "set Ball/Round.shape = new CircleShape2D")
        session = Session(self.game, self.game.parent / "session")
        self.addCleanup(session.stop)
        session.start()
        session.ask({"cmd": "play", "ticks": 120})
        self.assertAlmostEqual(session.ask({"cmd": "feel", "node": "Ball"})["position"][1], 590, delta=1.5)  # landed on it
        for wrong in ("frames run from res://sheet.png 3x1", "frames run from res://sheet.png 2x2 only 2-9"):
            with self.assertRaises(ModotError):
                self.edit(wrong, file="hero.tres")
        with self.assertRaises(ModotError):
            self.edit("paint Map 0,0 with 7,7")
        made = make.settings(self.game, ["bus Music -6 to Master", "bus Drums to Music"])["results"]
        self.assertEqual(made, ["Master: 0.0 dB", "Music: -6.0 dB to Master", "Drums: 0.0 dB to Music"])
        self.assertEqual(len(make.settings(self.game, ["unbus Drums"])["results"]), 2)

    def test_settings(self):
        make.settings(self.game, ["set display/window/size/viewport_width = 640", "action jump key:Space pad:a stick:left_y-",
                                  "autoload Score res://player.gd"])
        shown = make.settings(self.game, [])["changed_from_default"]
        self.assertEqual(shown["display/window/size/viewport_width"], 640)
        self.assertEqual(len(shown["input/jump"]), 3)
        self.assertIn("autoload/Score", shown)
        make.settings(self.game, ["unaction jump", "unautoload Score", "reset display/window/size/viewport_width"])
        self.assertFalse({"input/jump", "autoload/Score", "display/window/size/viewport_width"}
                         & set(make.settings(self.game, [])["changed_from_default"]))
        with self.assertRaises(ModotError) as caught:
            make.settings(self.game, ["set display/window/size/viewport_widht = 640"])
        self.assertIn("display/window/size/viewport_width", caught.exception.extra["alike"])

    def test_layout_as_the_editors_anchor_menu(self):
        """`layout` places a Control as the editor's anchor menu does, and `set .anchors_preset` does the same. What
        can't be laid out is refused, not saved as nothing (#121)."""
        make.settings(self.game, ["set display/window/size/viewport_width = 640", "set display/window/size/viewport_height = 360"])
        made = make.edit(self.game, "ui.tscn", [
            "new Control Menu", "layout . full rect", "add ColorRect Bg", "set Bg.anchors_preset = 15",
            "add VBoxContainer Box", "set Box.custom_minimum_size = Vector2(200, 100)", "layout Box center",
            "add Label Top", "set Top.text = Score", "layout Top top wide", "add Label Inside in Box"], False)
        self.assertNotIn("results", made)  # nothing "became" something else
        before = (self.game / "ui.tscn").read_text()
        for step, words in (("layout Box/Inside center", "container"), ("set Box/Inside.anchors_preset = 8", "container"),
                            ("set Bg.anchors_preset = 16", "0 (top left) to 15 (full rect)"), ("layout Bg middle", "no layout"),
                            ("layout Top.text center", "No node")):
            with self.assertRaises(ModotError, msg=step) as caught:
                make.edit(self.game, "ui.tscn", [step], False)
            self.assertIn(words, str(caught.exception), step)
        self.assertEqual((self.game / "ui.tscn").read_text(), before)
        session = Session(self.game, self.game.parent / "session")
        self.addCleanup(session.stop)
        session.start(scene="res://ui.tscn", code=True)
        rect = lambda node: json.loads(session.ask({"cmd": "eval", "ticks": 2, "code": (
            f'var n = tree.current_scene.get_node("{node}")\n[n.position.x, n.position.y, n.size.x, n.size.y]')})["value"])
        self.assertEqual(rect("."), [0, 0, 640, 360])
        self.assertEqual(rect("Bg"), [0, 0, 640, 360])
        self.assertEqual(rect("Box"), [220, 130, 200, 100])
        self.assertEqual(rect("Top")[:3], [0, 0, 640])

    def test_a_setting_that_is_set_is_written(self):
        """Godot leaves a setting out of project.godot when it equals the default of the Godot that saves it. The
        trimmed Godot's renderer default is gl_compatibility, the standard one's forward_plus, so a game set to
        gl_compatibility by standalone modot was forward_plus everywhere else (#120)."""
        self.assertEqual(project_renderer(Path(self.kept.name) / "fresh"), "gl_compatibility")  # as modot new made it
        make.settings(self.game, ["set rendering/renderer/rendering_method = gl_compatibility",
                                  "set display/window/size/viewport_width = 1152"])  # Godot's own default
        make.settings(self.game, ['set application/config/name = "Other"'])  # a later save keeps them too
        text = (self.game / "project.godot").read_text()
        self.assertIn('renderer/rendering_method="gl_compatibility"', text)
        self.assertIn("window/size/viewport_width=1152", text)
        self.assertEqual(project_renderer(self.game), "gl_compatibility")
        make.settings(self.game, ["set display/window/size/viewport_width = 640", "reset display/window/size/viewport_width"])
        self.assertNotIn("viewport_width", (self.game / "project.godot").read_text())

    def test_what_godot_counts_at_exit_fails_nothing(self):
        """A resource the game holds in a cycle is still in use when Godot quits, and Godot says so in an ERROR line.
        The game ran all the same: edit, check and a built game's start don't fail on that line alone (#118)."""
        make.edit(self.game, "held.tres", ["new Gradient"], False)
        (self.game / "keep.gd").write_text('extends Node\n\nvar held: Resource\n\n\nfunc _ready() -> void:\n'
                                           '\theld = load("res://held.tres")\n\theld.set_meta("me", held)  # never freed\n')
        make.settings(self.game, ["autoload Keep res://keep.gd"])
        self.assertNotIn("errors", self.edit("set Player.position = Vector2(10, 10)"))
        checked = check(self.game)
        self.assertTrue(checked["ok"], checked)
        self.assertNotIn("errors", checked)
        self.assertEqual(package.try_out(find_godot(self.game), "--path", str(self.game)), (0, []))
        (self.game / "keep.gd").write_text((self.game / "keep.gd").read_text() + '\tpush_error("a real one")\n')
        self.assertFalse(check(self.game)["ok"])  # a real error still counts
        errors = package.try_out(find_godot(self.game), "--path", str(self.game))[1]
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("a real one", errors[0])

    def test_moving_files_keeps_the_game_whole(self):
        (self.game / "dot.png").write_bytes(tiny_png())
        import_new(self.game)
        self.edit("add Sprite2D Dot", "set Dot.texture = res://dot.png")
        self.assertEqual(filing.uses(self.game, "dot.png")["used_by"], ["res://main.tscn"])
        filing.imports(self.game, ["*.png", "mipmaps/generate=true"])
        filing.move(self.game, "dot.png", "art/ball.png")
        self.assertEqual(filing.move(self.game, "player.gd", "actors/hero.gd")["updated"], ["res://main.tscn"])
        self.assertEqual(filing.move(self.game, "actors", "people")["updated"], ["res://main.tscn"])
        self.assertEqual(self.nodes()["Dot"]["set"]["texture"], "res://art/ball.png")
        self.assertIn("mipmaps/generate=true", (self.game / "art/ball.png.import").read_text())
        self.assertEqual(import_new(self.game), [])
        self.assertTrue(check(self.game)["ok"], check(self.game))
        self.assertEqual(filing.unused(self.game)["unused"], [])
        with self.assertRaises(ModotError) as caught:
            filing.imports(self.game, ["art/ball.png", "nope=1"])
        self.assertIn("mipmaps/generate", caught.exception.extra["settings"])


class Keeping(unittest.TestCase):
    """Editing never loses anything quietly. Each of these once said "saved" and dropped something."""

    @classmethod
    def setUpClass(cls):
        cls.kept = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.kept.cleanup)
        game = Path(cls.kept.name) / "fresh"
        make.new(game, "Keeping")
        (game / "boss.gd").write_text(BOSS)
        (game / "weapon.gd").write_text("class_name Weapon\nextends Resource\n\n@export var damage := 1\n")
        import_new(game)
        make.edit(game, "foe.tscn", ["new Node2D Foe", "add Node2D Body", "add Timer Clock", "add Node2D Hand in Body",
                                     "connect Clock.timeout -> .queue_redraw"], False)
        make.edit(game, "boss.tscn", ["new Node2D Boss", "set .script = res://boss.gd", "set .hp = 999", "add Node2D Pal",
                                      "add res://foe.tscn Foe", "connect .died -> Pal.hide"], False)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.game = Path(temp.name) / "game"
        shutil.copytree(Path(self.kept.name) / "fresh", self.game)

    def edit(self, *steps, file="boss.tscn"):
        return make.edit(self.game, file, steps, False)

    def text(self, file="boss.tscn"):
        return (self.game / file).read_text()

    def refused(self, *steps, file="boss.tscn"):
        """Says no, and leaves the file alone."""
        before = self.text(file)
        with self.assertRaises(ModotError, msg=steps) as caught:
            self.edit(*steps, file=file)
        self.assertEqual(self.text(file), before)
        return str(caught.exception) + json.dumps(caught.exception.extra)

    def test_a_scene_with_broken_parts_is_not_saved(self):
        (self.game / "boss.gd").write_text(BOSS + "\nfunc oops(:\n")
        self.assertIn("boss.gd", self.refused("add Node2D New"))
        (self.game / "boss.gd").write_text(BOSS.replace("hp", "health"))
        self.assertIn("hp", self.refused("add Node2D New"))
        (self.game / "boss.gd").write_text(BOSS)
        (self.game / "foe.tscn").unlink()
        self.assertIn("foe.tscn", self.refused("add Node2D New"))

    def test_a_missing_part_deep_inside(self):
        foe = self.text("foe.tscn").replace('[node name="Foe"', '[ext_resource type="Texture2D" path="res://gone.png" id="9_gone"]\n\n'
                                             '[node name="Foe"', 1)
        (self.game / "foe.tscn").write_text(foe + '\n[node name="Look" type="Sprite2D" parent="."]\ntexture = ExtResource("9_gone")\n')
        self.assertIn("gone.png", self.refused("add Node2D New"))

    def test_a_different_resource_is_not_the_same(self):
        (self.game / "same.gd").write_text(
            "extends SceneTree\n\nfunc _initialize() -> void:\n"
            f"\tvar hand: Object = load({json.dumps(make.HAND.resolve().as_posix())}).new()\n"
            "\tvar small := CircleShape2D.new()\n\tsmall.radius = 5\n\tvar big := CircleShape2D.new()\n\tbig.radius = 6\n"
            "\tvar alike := CircleShape2D.new()\n\talike.radius = 5\n"
            "\tprint(\"same: \", JSON.stringify([hand._same(small, big), hand._same(small, alike), hand._same(small, RectangleShape2D.new())]))\n"
            "\thand.free()\n\tquit()\n")
        said = subprocess.run([make.find_importer(), "--headless", "--path", str(self.game), "--script", "res://same.gd"],
                              capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL).stdout
        self.assertIn("same: [false,true,false]", said)

    def test_import_notes_cant_reach_outside(self):
        victim = self.game.parent / "victim.txt"
        victim.write_text("keep me")
        (self.game / "dot.png").write_bytes(tiny_png())
        (self.game / "text.csv").write_text("keys,en\nHI,Hello\n")
        import_new(self.game)
        for name, line in (("dot.png.import", "dest_files=["), ("text.csv.import", "files=[")):
            note = self.game / name
            note.write_text(note.read_text().replace("\n" + line, "\n" + line + '"res://../victim.txt", ', 1))
            self.assertIn("res://../victim.txt", note.read_text())
        before = self.text("dot.png.import")
        for move in (("dot.png", "art/dot.png"), ("text.csv", "words/text.csv")):
            with self.assertRaises(ModotError):
                filing.move(self.game, *move)
            self.assertTrue((self.game / move[0]).is_file())
        with self.assertRaises(ModotError):
            filing.imports(self.game, ["dot.png", "mipmaps/generate=true"])
        self.assertEqual(self.text("dot.png.import"), before)
        self.assertEqual(victim.read_text(), "keep me")

    def test_a_project_reached_through_a_link(self):
        link = self.game.parent / "link"
        try:
            link.symlink_to(self.game, target_is_directory=True)
        except OSError:
            self.skipTest("this system can't make links here")
        (self.game / "lib").mkdir()
        (self.game / "lib/base.gd").write_text("extends Node\n")
        (self.game / "lib/derived.gd").write_text('extends "base.gd"\n')
        self.assertEqual(filing.uses(link, "lib/base.gd")["used_by"], ["res://lib/derived.gd"])
        with self.assertRaises(ModotError):
            filing.move(link, "lib/base.gd", "base.gd")

    def test_links_out_of_the_project_are_not_followed(self):
        outside = self.game.parent / "outside"
        outside.mkdir()
        (outside / "theirs.gd").write_text("extends Node\n")
        try:
            (self.game / "out").symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("this system can't make links here")
        for move in (("out/theirs.gd", "theirs.gd"), ("weapon.gd", "out/weapon.gd"), ("weapon.gd", "out/"),
                     ("weapon.gd", "out/../weapon2.gd"), ("out/../weapon.gd", "weapon2.gd")):
            with self.assertRaises(ModotError, msg=move):
                filing.move(self.game, *move)
        for made in ("out/made.tscn", "out/../made.tscn"):
            with self.assertRaises(ModotError, msg=made):
                make.edit(self.game, made, ["new Node2D Made"], False)
        self.assertFalse((self.game / "made.tscn").exists())
        with self.assertRaises(ModotError):
            filing.uses(self.game, "out/theirs.gd")
        self.assertEqual(sorted(p.name for p in outside.iterdir()), ["theirs.gd"])
        self.assertTrue((self.game / "weapon.gd").is_file())

    def test_a_move_never_reaches_through_a_link(self):
        outside = self.game.parent / "outside"
        outside.mkdir()
        (outside / "x.gd").write_text('extends Node\nvar art := "res://a.png"\n')
        (self.game / "a.png").write_bytes(tiny_png())
        import_new(self.game)
        try:
            (self.game / "link").symlink_to(outside, target_is_directory=True)
            (self.game / "round").symlink_to(self.game, target_is_directory=True)  # a link back into the project
            (self.game / "trap.gd").symlink_to(outside / "x.gd")  # a file of its own outside
        except OSError:
            self.skipTest("this system can't make links here")
        moved = filing.move(self.game, "a.png", "b.png")
        self.assertEqual(moved["links_out"], ["res://link", "res://trap.gd"])  # Godot's own import does follow them
        self.assertEqual((outside / "x.gd").read_text(), 'extends Node\nvar art := "res://a.png"\n')
        self.assertTrue((self.game / "b.png").is_file())
        filing.imports(self.game, ["b.png", "mipmaps/generate=true"])  # the link round in a circle is read once
        self.assertEqual(filing.uses(self.game, "b.png")["used_by"], [])
        # Were a file outside ever listed, the move is refused before it changes anything, not half way.
        def follows_links(folder):
            for at, folders, names in os.walk(folder, followlinks=True):
                folders[:] = [f for f in folders if f not in (".godot", "round")]
                yield from (Path(at) / n for n in names if not n.startswith("."))

        (self.game / "c.gd").write_text('extends Node\nvar art := "res://b.png"\n')
        (outside / "x.gd").write_text('extends Node\nvar art := "res://b.png"\n')
        before = {f: f.read_bytes() for f in [*follows_links(self.game), outside / "x.gd"]}
        with mock.patch("modot.filing.files", follows_links), self.assertRaises(ModotError):
            filing.move(self.game, "b.png", "d.png")
        self.assertEqual({f: f.read_bytes() for f in before}, before)
        self.assertFalse((self.game / "d.png").exists())

    def test_a_link_to_the_folder_that_moves(self):
        (self.game / "sub").mkdir()
        (self.game / "sub/y.gd").write_text("extends Node\n")
        (self.game / "sub/x.gd").write_text('extends "res://sub/y.gd"\n')
        (self.game / "other.gd").write_text('extends "res://sub/y.gd"\n')
        try:
            (self.game / "ln").symlink_to(self.game / "sub", target_is_directory=True)  # sorts before sub
        except OSError:
            self.skipTest("this system can't make links here")
        listed = [f.relative_to(self.game).as_posix() for f in ready.files(self.game)]
        self.assertIn("sub/x.gd", listed)
        self.assertFalse(any(name.startswith("ln/") for name in listed), listed)  # each file once, by its own path
        filing.move(self.game, "sub", "sub2")
        self.assertFalse((self.game / "sub").exists())
        for name in ("sub2/x.gd", "other.gd"):
            self.assertEqual(self.text(name), 'extends "res://sub2/y.gd"\n', name)

    def test_links_dont_move(self):
        (self.game / "sub/lib").mkdir(parents=True)
        (self.game / "sub/lib/x.gd").write_text("extends Node\n")
        for notes in (self.game / "notes.txt", self.game.parent / "notes.txt"):
            notes.write_text("see res://sub/lib/x.gd\n")
        try:  # inside the project now, but outside once the folder is one level higher
            (self.game / "sub/lib/peek.txt").symlink_to(Path("..") / ".." / "notes.txt")
        except OSError:
            self.skipTest("this system can't make links here")
        self.assertEqual((self.game / "sub/lib/peek.txt").resolve(), (self.game / "notes.txt").resolve())
        with self.assertRaises(ModotError) as refused:
            filing.move(self.game, "sub/lib", "lib")
        self.assertIn("res://sub/lib/peek.txt", refused.exception.extra["links"])
        self.assertEqual((self.game.parent / "notes.txt").read_text(), "see res://sub/lib/x.gd\n")
        self.assertEqual((self.game / "notes.txt").read_text(), "see res://sub/lib/x.gd\n")
        self.assertTrue((self.game / "sub/lib/x.gd").is_file())

    def test_the_files_id_stays(self):
        first = self.text().split("\n")[0]
        self.assertIn('uid="uid://', first)
        self.edit("add Node2D New")
        self.assertEqual(self.text().split("\n")[0], first)

    def test_the_inside_of_another_scene(self):
        for step in ("set Foe/Body.position = Vector2(5, 5)", "group Foe/Body enemies", "add Node2D Deep in Foe/Body",
                     "connect Foe/Clock.timeout -> .hide"):
            self.assertIn("editable Foe", self.refused(step))
        self.edit("editable Foe", "set Foe/Body.position = Vector2(5, 5)", "group Foe/Body enemies", "add Node2D Deep in Foe/Body",
                  "connect Foe/Clock.timeout -> .hide")
        for wanted in ("position = Vector2(5, 5)", "enemies", 'name="Deep"', 'method="hide"', "editable path"):
            self.assertIn(wanted, self.text())
        self.edit("copy Foe Twin")
        self.assertNotIn("queue_redraw", self.text())  # comes with the scene, and must not be doubled
        self.assertIn('[editable path="Twin"]', self.text())  # the copy keeps its changes

    def test_inherited_scenes(self):
        (self.game / "child.tscn").write_text('[gd_scene format=3]\n\n[ext_resource type="PackedScene" path="res://foe.tscn" id="1"]\n\n'
                                              '[node name="Child" instance=ExtResource("1")]\n')
        self.edit("set Body.position = Vector2(7, 7)", "add Node2D Extra", file="child.tscn")
        self.assertIn("Vector2(7, 7)", self.text("child.tscn"))
        for step in ("rename Body Torso", "remove Clock"):
            self.assertIn("comes from the scene this one inherits", self.refused(step, file="child.tscn"))
        self.refused("disconnect Clock.timeout -> .queue_redraw", file="child.tscn")

    def test_typed_lists_and_own_classes(self):
        self.edit('set .names = ["a", "b"]', "set .spots = [Vector2(1, 2)]", 'set .scores = {"a": 1}', 'set .pals = [node("Pal")]',
                  "set .weapon = new Weapon", "set .weapon.damage = 7")
        for wanted in ('Array[String](["a", "b"])', "Vector2(1, 2)", '"a": 1', 'NodePath("Pal")', "damage = 7"):
            self.assertIn(wanted, self.text())
        self.refused("set .weapon = new CircleShape2D")
        self.refused('set .spots = ["left"]')

    def test_renames_reach_lists_and_text_is_left_alone(self):
        self.edit('set .paths = [NodePath("Pal")]', "add Label Sign", 'set Sign.text = "Use Node.PROCESS_MODE_ALWAYS here"', "set Pal.name = Buddy")
        self.assertIn('NodePath("Buddy")', self.text())
        self.assertIn("Use Node.PROCESS_MODE_ALWAYS here", self.text())

    def test_steps_that_fail_inside_godot(self):
        self.refused('call Pal.set_position("abc")')
        self.refused("move Pal at 50")
        self.refused("set Pal.owner = null")
        for step in ("autoload 2bad res://boss.gd", "autoload Art res://icon.svg", "action jump key:A deadzone ."):
            with self.assertRaises(ModotError):
                make.settings(self.game, [step])
        make.settings(self.game, ["action save key:Meta+S"])
        self.assertRegex(self.text("project.godot"), r'"meta_pressed": ?true')  # Godot 4.6 writes no space

    def test_moving(self):
        write = lambda name, text: (self.game / name).write_bytes(text.encode())
        (self.game / "lib").mkdir()
        write("lib/base.gd", "extends Node\n")
        write("lib/derived.gd", 'extends "base.gd"\n')
        self.assertEqual(filing.uses(self.game, "lib/base.gd")["used_by"], ["res://lib/derived.gd"])
        with self.assertRaises(ModotError):
            filing.move(self.game, "lib/base.gd", "base.gd")
        with self.assertRaises(ModotError):
            filing.uses(self.game, "Boss.gd")  # the finished game would not find it either
        write("opener.gd", 'extends Node\r\nvar at := "res://lib"\r\nvar one := "res://weapon.gd"\r\n')
        filing.move(self.game, "lib", "code")
        filing.move(self.game, "weapon.gd", "things/")
        self.assertEqual((self.game / "opener.gd").read_bytes(),
                         b'extends Node\r\nvar at := "res://code"\r\nvar one := "res://things/weapon.gd"\r\n')
        write("text.csv", "keys,en,de\nHI,Hello,Hallo\n")
        import_new(self.game)
        make.settings(self.game, ['set internationalization/locale/translations = PackedStringArray("res://text.en.translation")'])
        filing.move(self.game, "text.csv", "words/all.csv")
        self.assertTrue((self.game / "words/all.en.translation").is_file())
        self.assertFalse((self.game / "text.en.translation").exists())
        self.assertIn("res://words/all.en.translation", self.text("project.godot"))

    def test_a_failed_import_puts_the_old_settings_back(self):
        (self.game / "dot.png").write_bytes(tiny_png())
        import_new(self.game)
        note = self.game / "dot.png.import"
        before = note.read_text()

        def godot_refuses(project, *_, **__):  # as Godot marks a file it could not import with these settings
            if "mipmaps/generate=true" in note.read_text():
                note.write_text(note.read_text().replace("[remap]\n", "[remap]\n\nvalid=false\n", 1))

        def godot_fails(project, *_, **__):
            if "mipmaps/generate=true" in note.read_text():
                raise ModotError("The import failed.")

        for godot in (godot_refuses, godot_fails):
            with mock.patch("modot.filing.import_new", godot), self.assertRaises(ModotError):
                filing.imports(self.game, ["dot.png", "mipmaps/generate=true"])
            self.assertEqual(note.read_text(), before, godot.__name__)

    def test_bad_import_settings_change_nothing(self):
        (self.game / "dot.png").write_bytes(tiny_png())
        import_new(self.game)
        filing.imports(self.game, ["dot.png", "mipmaps/generate=true"])
        before = self.text("dot.png.import")
        for bad in ("compress/mode=banana", "mipmaps/generate=7"):
            with self.assertRaises(ModotError):
                filing.imports(self.game, ["dot.png", bad])
        self.assertEqual(self.text("dot.png.import"), before)


class Building(unittest.TestCase):
    """Uses the installed Godot as the program that runs the finished game, so nothing is downloaded."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.game = self.temp / "game"
        shutil.copytree(GAME, self.game)
        # Real ones, once they have been built. Otherwise the full Godot, which has 3D, stands in for both.
        given = os.environ.get("MODOT_TEST_TEMPLATE")
        template = Path(given) if given else self.temp / "template.zip"
        if not given:
            with zipfile.ZipFile(template, "w") as out:
                program = find_godot().replace("_console", "")
                out.write(program, "game.exe" if sys.platform == "win32" else "game")
        given3d = os.environ.get("MODOT_TEST_TEMPLATE3D")
        self.template3d = Path(given3d) if given3d else None if given else template
        self.addCleanup(setattr, package, "PACKING", package.PACKING)
        package.PACKING = zipfile.ZIP_STORED  # the full Godot takes long to compress
        self.real_template = package.template
        self.addCleanup(setattr, package, "template", package.template)
        self.asked = []
        package.template = lambda system, three_d=False, *rest: self.asked.append(three_d) or (self.template3d if three_d else template)

    def test_builds_a_game_that_starts_by_itself(self):
        result = package.build(self.game, [package.this_system()], self.temp / "out")
        built = result["built"][package.this_system()]
        self.assertIs(built["starts"], True, built)
        with zipfile.ZipFile(built["zip"]) as archive:
            self.assertTrue(any(name.endswith(".pck") for name in archive.namelist()))
        self.assertFalse((self.game / "export_presets.cfg").exists())
        shutil.rmtree(self.game)  # the finished game must not need the project
        self.assertEqual(package.try_out(Path(built["program"])), (0, []))

    def test_progress_goes_to_stderr_and_stdout_stays_one_json_object(self):
        """A build takes minutes: each stage says so on stderr, and the answer on stdout is still one object."""
        printed, said = io.StringIO(), io.StringIO()
        printed.reconfigure = lambda **_: None
        with mock.patch("sys.stdout", printed), mock.patch("sys.stderr", said), \
                mock.patch("sys.argv", ["modot", "build", "-p", str(self.game), "--out", str(self.temp / "out")]), \
                self.assertRaises(SystemExit):
            main()
        answer = json.loads(printed.getvalue())  # one JSON object and nothing else
        self.assertIs(answer["built"][package.this_system()]["starts"], True, answer)
        lines = said.getvalue().splitlines()
        for stage in ("packing", "assembling", "trying"):
            self.assertTrue(any(stage in line for line in lines), (stage, lines))

    def test_a_download_says_which_file_and_how_big(self):
        source = self.temp / "modot-template-x.zip"
        source.write_bytes(b"x" * 3_000_000)
        said = io.StringIO()
        with mock.patch("sys.stderr", said):
            package._fetch(source.as_uri(), self.temp / "kept.part")
        self.assertIn("downloading modot-template-x.zip (3.0 MB)", said.getvalue())

    def test_games_for_other_renderers_still_draw(self):
        """The test game sets no renderer, which means Forward+, and the small players don't have it."""
        project = self.game / "project.godot"
        self.assertEqual(package.use_opengl(self.game), "forward_plus")
        self.assertIn('[rendering]\n\nrenderer/rendering_method="gl_compatibility"', project.read_text())
        project.write_text(project.read_text().replace('="gl_compat', '.mobile="mobile"\nrenderer/rendering_method="mobile"\nother="gl_compat'))
        self.assertEqual(package.use_opengl(self.game), "mobile")
        self.assertEqual(project.read_text().count("rendering_method"), 1)
        self.assertEqual(package.use_opengl(self.game), "gl_compatibility")

    @unittest.skipIf(DRAW == "off", "nothing to draw on")
    def test_the_finished_game_opens_a_window(self):
        built = package.build(self.game, [package.this_system()], self.temp / "out")["built"][package.this_system()]
        env, display = dict(os.environ), None
        if DRAW == "hidden":
            display, env["DISPLAY"] = start_display(self.temp / "display.log")
        try:
            done = subprocess.run([built["program"], "--audio-driver", "Dummy", "--quit-after", "30"], env=env, timeout=60,
                                  capture_output=True, text=True, stdin=subprocess.DEVNULL)
        finally:
            if display:
                display.kill()
                display.wait()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_bots_and_tests_stay_out(self):
        (self.game / "tests").mkdir()
        (self.game / "tests/secret.gd").write_text("extends Node\n")
        package.make_pack(self.game, self.temp / "game.pck")
        contents = (self.temp / "game.pck").read_bytes()
        self.assertIn(b"things.json", contents)
        self.assertNotIn(b"secret.gd", contents)
        self.assertNotIn(b"modot/bot.gd", contents)

    def test_the_finished_game_has_no_harness_or_eval(self):
        session = Session(self.game, self.temp / "session")  # played with eval first, as a game being made is
        try:
            session.start(code=True)
            self.assertEqual(session.ask({"cmd": "eval", "code": "1 + 1", "ticks": 60})["value"], 2)
        finally:
            session.stop()
        package.make_pack(self.game, self.temp / "game.pck")
        contents = (self.temp / "game.pck").read_bytes()
        self.assertIn(b"main.gd", contents)
        for name in (b"harness", b"eye.gd", b"allow-eval", b"modot-token"):
            self.assertFalse(name in contents, name)

    def test_the_finished_game_ignores_the_harness(self):
        """Run as modot runs a game: the program that plays the finished game doesn't take a script from outside its
        pack, so nobody can drive it with modot's harness. Godot's own export templates and modot's are tried, where
        they are here; the stand-in template, a whole Godot, would take it."""
        package.make_pack(self.game, self.temp / "game.pck")
        programs = {}
        if os.environ.get("MODOT_TEST_TEMPLATE"):
            programs["modot's template"] = self.real_template_program()
        version = subprocess.run([find_godot(), "--version"], capture_output=True, text=True).stdout.strip()
        stock = {"linux": Path.home() / ".local/share/godot/export_templates", "win32": Path(os.environ.get("APPDATA", "")) / "Godot/export_templates"}
        folder = stock.get(sys.platform, Path("/nowhere")) / ".".join(version.split(".")[:4]).replace(".official", "")
        for kind in ("release", "debug"):
            name = f"windows_{kind}_x86_64.exe" if sys.platform == "win32" else f"linux_{kind}.x86_64"
            if (folder / name).is_file():
                programs[f"Godot's {kind} template"] = folder / name
        if not programs:
            self.skipTest("no export template here: Godot's own aren't installed, and MODOT_TEST_TEMPLATE isn't set")
        harness = Path(package.__file__).with_name("harness.gd")
        for kind, template in programs.items():
            with self.subTest(kind):
                place = self.temp / kind.replace("'", "").replace(" ", "-")
                place.mkdir()
                program = place / ("game.exe" if sys.platform == "win32" else "game")
                shutil.copy(template, program)
                program.chmod(0o755)
                shutil.copy(self.temp / "game.pck", place / "game.pck")
                (place / "token").write_text("0" * 32)
                subprocess.run([str(program), "--headless", "--fixed-fps", "60", "--quit-after", "60", "--script", str(harness),
                                "--", f"--modot-ready={(place / 'ready').as_posix()}", f"--modot-token-file={(place / 'token').as_posix()}",
                                "--modot-allow-eval=on"], cwd=place, capture_output=True, timeout=60, env=game_environment())
                self.assertFalse((place / "ready").exists())  # it never listened
                self.assertTrue((place / "token").exists())  # nor read its token

    def real_template_program(self):
        with zipfile.ZipFile(os.environ["MODOT_TEST_TEMPLATE"]) as archive:
            name = next(n for n in archive.namelist() if Path(n).stem == "game")
            archive.extract(name, self.temp / "template")
        return self.temp / "template" / name

    @unittest.skipUnless(os.environ.get("MODOT_TEST_TEMPLATE"), "the stand-in template is a whole Godot, debugger and all")
    def test_the_finished_game_has_no_debugger(self):
        main = self.game / "main.gd"
        main.write_text(main.read_text().replace("func _ready() -> void:", "func _ready() -> void:\n	breakpoint", 1))
        built = package.build(self.game, [package.this_system()], self.temp / "out")["built"][package.this_system()]
        done = subprocess.run([built["program"], "--headless", "--debug", "--quit-after", "30"], input="c\n" * 20,
                              capture_output=True, text=True, timeout=60, env=game_environment())
        self.assertNotIn("Debugger Break", done.stdout + done.stderr)
        self.assertNotIn("debug>", done.stdout + done.stderr)

    def test_a_game_that_breaks_is_not_called_good(self):
        main = self.game / "main.gd"
        main.write_text(main.read_text().replace("func _ready() -> void:", "func _ready() -> void:\n	get_node(\"Nope\").free()", 1))
        result = package.build(self.game, [package.this_system()], self.temp / "out")
        self.assertIs(result["ok"], False)

    def test_nobody_elses_files_are_touched(self):
        for folder in (self.game / "builds", self.temp / f"out/modot test game-{package.this_system()}"):
            folder.mkdir(parents=True)
            (folder / "castle.txt").write_text("mine")
        for out in (None, self.temp / "out", self.game, self.temp):
            with self.assertRaises(ModotError):
                package.build(self.game, [package.this_system()], out)
        self.assertEqual(len(list(self.temp.rglob("castle.txt"))), 2)
        self.assertFalse((self.game / "builds/.gdignore").exists())

    def test_names_and_filters_from_the_project(self):
        project = self.game / "project.godot"
        project.write_text(project.read_text().replace('"modot test game"', '"Say \\"Hi\\"\nnow"'))
        self.assertEqual(package._setting(self.game, "config/name"), 'Say "Hi"\nnow')
        (self.game / "export_presets.cfg").write_text('include_filter="*.dat"\nexclude_filter=""\n')
        include, _ = package._filters(self.game)
        self.assertIn("*.dat", include)
        self.assertIn("*.json", include)

    def test_a_broken_download_is_not_kept(self):
        self.addCleanup(setattr, package, "RELEASE", package.RELEASE)
        self.addCleanup(setattr, package, "data_folder", package.data_folder)
        served = self.temp / f"modot-template-{package.SYSTEMS['linux']}.zip"
        served.write_bytes(b"PK half a file")
        (self.temp / "SHA256SUMS.txt").write_text(f"{hashlib.sha256(b'PK half a file').hexdigest()}  {served.name}\n")
        package.RELEASE, package.data_folder = self.temp.as_uri(), lambda: self.temp / "data"
        with self.assertRaises(ModotError), mock.patch.object(package, "engine_folder", lambda: None):
            self.real_template("linux")
        self.assertEqual([p for p in (self.temp / "data").rglob("*") if p.is_file()], [])

    def test_3d_games_are_built_with_the_3d_template(self):
        if self.template3d is None:
            self.skipTest("no template with 3D was given in MODOT_TEST_TEMPLATE3D")
        ThreeD.needs_3d_player(self)
        game = self.temp / "game3d"
        shutil.copytree(GAME.with_name("game3d"), game)
        import_new(game)
        result = package.build(game, [package.this_system()], self.temp / "out")
        built = result["built"][package.this_system()]
        self.assertIs(built["starts"], True, built)
        self.assertEqual(self.asked, [True])
        # The game keeps Forward+ where the template has it, and is set to OpenGL, with a note, where it hasn't.
        from modot.platform import card_renderers
        if card_renderers(self.template3d):
            self.assertEqual(result["renderer"], "forward_plus")
            self.assertNotIn("note", result)
        else:
            self.assertEqual(result["renderer"], "gl_compatibility")
            self.assertIn("forward_plus", result["note"])
        package.build(self.game, [package.this_system()], self.temp / "out")
        self.assertEqual(self.asked, [True, False])

    def test_the_3d_template_is_its_own_download(self):
        self.addCleanup(setattr, package, "RELEASE", package.RELEASE)
        self.addCleanup(setattr, package, "data_folder", package.data_folder)
        served = self.temp / f"modot-template3d-{package.SYSTEMS['linux']}.zip"
        with zipfile.ZipFile(served, "w") as archive:
            archive.writestr("game", b"a program")
        (self.temp / "SHA256SUMS.txt").write_text(f"{hashlib.sha256(served.read_bytes()).hexdigest()}  {served.name}\n")
        package.RELEASE, package.data_folder = self.temp.as_uri(), lambda: self.temp / "data"
        with mock.patch.object(package, "engine_folder", lambda: None):
            self.assertEqual(self.real_template("linux", three_d=True).name, f"modot-template3d-{package.SYSTEMS['linux']}.zip")

    def test_a_download_must_match_the_release_sums(self):
        self.addCleanup(setattr, package, "RELEASE", package.RELEASE)
        self.addCleanup(setattr, package, "data_folder", package.data_folder)
        package.RELEASE, package.data_folder = self.temp.as_uri(), lambda: self.temp / "data"
        served = self.temp / f"modot-template-{package.SYSTEMS['linux']}.zip"
        with zipfile.ZipFile(served, "w") as archive:
            archive.writestr("game", b"a program")
        right = hashlib.sha256(served.read_bytes()).hexdigest()
        sums = self.temp / "SHA256SUMS.txt"
        kept = lambda: [p for p in (self.temp / "data").rglob("*") if p.is_file()]
        with mock.patch.object(package, "engine_folder", lambda: None):
            sums.write_text(f"{'0' * 64}  {served.name}\n")  # changed on the way
            with self.assertRaises(ModotError) as caught:
                self.real_template("linux")
            self.assertEqual(caught.exception.extra["file"], served.name)
            self.assertEqual(kept(), [])
            sums.unlink()  # an old release, without sums
            with self.assertRaisesRegex(ModotError, "--allow-unchecked"):
                self.real_template("linux")
            self.assertEqual(kept(), [])
            notes = []
            self.assertTrue(self.real_template("linux", unchecked=True, notes=notes).is_file())
            self.assertEqual(notes, [package.UNCHECKED])
            for file in kept():
                file.unlink()
            sums.write_text(f"{right}  {served.name}\n")
            self.assertTrue(self.real_template("linux").is_file())

    def serve_template(self, sums=True):
        """A release in a folder, with one template, and its SHA256SUMS.txt when `sums`. Returns the template."""
        self.addCleanup(setattr, package, "RELEASE", package.RELEASE)
        self.addCleanup(setattr, package, "data_folder", package.data_folder)
        package.RELEASE, package.data_folder = self.temp.as_uri(), lambda: self.temp / "data"
        served = self.temp / f"modot-template-{package.SYSTEMS['linux']}.zip"
        with zipfile.ZipFile(served, "w") as archive:
            archive.writestr("game", b"the real program")
        if sums:
            (self.temp / "SHA256SUMS.txt").write_text(f"{hashlib.sha256(served.read_bytes()).hexdigest()}  {served.name}\n")
        patch = mock.patch.object(package, "engine_folder", lambda: None)
        patch.start()
        self.addCleanup(patch.stop)
        return served

    def other_zip(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("game", b"something else")

    def test_an_unchecked_download_is_kept_apart(self):
        served = self.serve_template(sums=False)
        notes = []
        used = self.real_template("linux", unchecked=True, notes=notes)
        self.assertEqual(used.parent.name, "unchecked")
        with self.assertRaisesRegex(ModotError, "--allow-unchecked"):  # not taken for a checked one later
            self.real_template("linux")
        notes = []
        self.assertEqual(self.real_template("linux", unchecked=True, notes=notes), used)  # kept, and still said
        self.assertEqual(notes, [package.UNCHECKED])
        self.assertEqual(used.read_bytes(), served.read_bytes())

    def test_a_kept_download_is_checked_each_time(self):
        served = self.serve_template()
        kept = self.real_template("linux")
        self.assertTrue(kept.with_name(kept.name + ".sha256").is_file())
        self.other_zip(kept)  # changed while it was kept
        self.assertEqual(self.real_template("linux").read_bytes(), served.read_bytes())  # downloaded again

    def test_a_download_kept_without_its_digest_counts_as_unchecked(self):
        served = self.serve_template()
        old = self.temp / "data" / "templates" / package.__version__ / served.name
        self.other_zip(old)  # kept by an older modot, which wrote no digest
        self.assertEqual(self.real_template("linux").read_bytes(), served.read_bytes())

    def tiny_export_project(self, template="", arch="x86_64"):
        """A made-up game of two scenes, each saying which it is, with one Linux export preset."""
        game = self.temp / "tiny"
        game.mkdir()
        (game / "project.godot").write_text('config_version=5\n\n[application]\n\nconfig/name="Tiny"\n'
                                            'run/main_scene="res://a.tscn"\n')
        for name in ("a", "b"):
            (game / f"{name}.gd").write_text(f'extends Node\n\nfunc _ready() -> void:\n\tprint("scene {name}")\n'
                                             "\tget_tree().quit()\n")
            (game / f"{name}.tscn").write_text(f'[gd_scene load_steps=2 format=3]\n[ext_resource type="Script" '
                                               f'path="res://{name}.gd" id="1"]\n[node name="{name}" type="Node"]\n'
                                               'script = ExtResource("1")\n')
        (game / "export_presets.cfg").write_text(
            '[preset.0]\n\nname="Laptop"\nplatform="Linux"\nrunnable=true\nexport_filter="all_resources"\n'
            'include_filter=""\nexclude_filter=""\nexport_path=""\n\n[preset.0.options]\n\n'
            f'custom_template/release={json.dumps(template)}\nbinary_format/embed_pck=false\n'
            f'binary_format/architecture="{arch}"\n')
        return game

    def full_godot(self):
        """Only the editor exports: standalone modot's players can't."""
        try:
            return exporting._editor()
        except ModotError:
            self.skipTest("no full Godot here: standalone modot can't export")

    def test_export_says_what_is_missing(self):
        game = self.tiny_export_project()
        empty = self.temp / "home"
        godot = self.full_godot()  # found before the home folder moves, which is where modot may keep it
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(empty), "APPDATA": str(empty), "HOME": str(empty),
                                          "MODOT_GODOT": godot}):
            with self.assertRaises(ModotError) as caught:
                exporting.export(game, "Laptop")
        self.assertIn("linux_release.x86_64", str(caught.exception))
        self.assertTrue(caught.exception.extra["template"].startswith(str(empty)), caught.exception.extra)
        with self.assertRaises(ModotError) as caught:
            exporting.export(game, "Phone")
        self.assertEqual(caught.exception.extra["presets"], ["Laptop"])
        with self.assertRaisesRegex(ModotError, "not in the project"):
            exporting.export(game, scene="res://c.tscn")
        (game / "export_presets.cfg").unlink()
        with self.assertRaisesRegex(ModotError, "no export presets"):
            exporting.export(game)

    @unittest.skipUnless(sys.platform.startswith("linux"), "a whole Godot stands in for the Linux template only")
    def test_export_a_release_build_that_starts_another_scene(self):
        arch = {"aarch64": "arm64", "arm64": "arm64"}.get(platform.machine().lower(), "x86_64")
        game = self.tiny_export_project(self.full_godot(), arch)  # a whole Godot can stand in for the template
        import_new(game)
        out = self.temp / "out" / f"tiny.{arch}"
        result = exporting.export(game, out=str(out), scene="b.tscn")
        self.assertEqual(result["exported"], str(out))
        self.assertTrue(Path(result["pck"]).is_file())
        self.assertGreater(result["megabytes"], 1)
        self.assertIn('run/main_scene="res://b.tscn"', (out.parent / "override.cfg").read_text())
        played = subprocess.run([str(out), "--headless"], capture_output=True, text=True, timeout=120)
        self.assertIn("scene b", played.stdout)
        self.assertNotIn("scene a", played.stdout)

    def test_modot_inside_a_project_gets_no_uid_files(self):
        """modot installed in a folder of the project, as a virtual environment there would put it: Godot must not
        take its scripts for the game's own and write .uid files beside them."""
        installed = self.game / "venv/lib/modot"
        shutil.copytree(Path(package.__file__).parent, installed, ignore=shutil.ignore_patterns("__pycache__", "*.uid"))
        ready._run_importer(self.game, [])  # Godot's own import, which looks at the whole project as the editor does
        self.assertEqual(sorted(p.name for p in installed.glob("*.uid")), [])
        self.assertNotIn("res://venv/lib/modot/harness.gd", check(self.game)["broken"])

    def test_unknown_systems_are_named(self):
        with self.assertRaises(ModotError) as caught:
            package.build(self.game, ["amiga"], self.temp / "out")
        self.assertIn("windows", caught.exception.extra["options"])


class Places(unittest.TestCase):
    """Clicks land where `look` says things are, however the game stretches its picture into the window."""
    setUp = Playing.setUp
    STRETCH = {
        "plain": "",
        # Drawn small and enlarged, as pixel art often is: the picture is the small one.
        "enlarged": 'window/stretch/mode="viewport"\nwindow/size/window_width_override=2304\nwindow/size/window_height_override=1296\n',
        # A window wider than the game: black bars left and right, which aren't in the picture.
        "bars": 'window/stretch/mode="canvas_items"\nwindow/stretch/aspect="keep"\n'
                'window/size/window_width_override=2304\nwindow/size/window_height_override=648\n',
    }

    def stretch(self, how):
        project = self.game / "project.godot"
        project.write_text(project.read_text() + "\n[display]\n\n" + self.STRETCH[how])

    def play(self, moves):
        events, ticks = parse_moves(moves)
        return self.session.ask({"cmd": "play", "events": events, "ticks": ticks})

    def clicks_and_drags(self, how, draw):
        self.stretch(how)
        self.session.start(draw=draw)
        # In the game: the button's top left corner at 400, 400, a 40 pixel crate at 600, 100, a 60 pixel shelf at 700, 100.
        menu, crate, shelf = [403, 403], [620, 120], [730, 130]
        if draw != "off":
            look = self.session.ask({"cmd": "look", "path": str(self.game.parent / "look.png")})
            seen = {item["name"]: item["rect"] for item in look["seen"]}
            # A screen smaller than the window asked for shrinks it. Only a stretched game shrinks with it, bars and all.
            scale = look["size"][1] / 648 if how == "bars" else 1
            for name, rect in (("Menu", [400, 400]), ("Crate", [600, 100, 40, 40])):
                for got, wanted in zip(seen[name], rect):
                    self.assertAlmostEqual(got, wanted * scale, delta=1, msg=f"{how}: {name} {seen[name]}, scale {scale}")
            middle = lambda rect: [round(rect[0] + rect[2] / 2), round(rect[1] + rect[3] / 2)]
            menu, crate, shelf = middle(seen["Menu"]), middle(seen["Crate"]), middle(seen["Shelf"])
        self.play(f"click {menu[0]} {menu[1]}, click Menu, drag {crate[0]} {crate[1]} to {shelf[0]} {shelf[1]}")
        feel = self.session.ask({"cmd": "feel", "node": "Main"})
        self.assertEqual((feel["pressed"], feel["dropped"]), (2, 1), f"{how}, drawn {draw}")

    def test_without_drawing(self):
        for how in self.STRETCH:
            with self.subTest(how):
                self.setUp()
                self.clicks_and_drags(how, "off")

    @unittest.skipIf(DRAW == "off", "nothing to draw on")
    def test_drawn(self):
        for how in self.STRETCH:
            with self.subTest(how):
                self.setUp()
                self.clicks_and_drags(how, DRAW)


@unittest.skipIf(DRAW == "off", "nothing to draw on")
class Pictures(unittest.TestCase):
    setUp = Playing.setUp

    def look(self, **options):
        path = self.game.parent / "look.png"
        return self.session.ask({"cmd": "look", "path": str(path), **options})

    def test_picture_shows_things_where_the_report_says(self):
        self.session.start(draw=DRAW)
        events, ticks = parse_moves("hold right 1s")
        self.session.ask({"cmd": "play", "events": events, "ticks": ticks})
        result = self.look()
        body = next(item for item in result["seen"] if item["name"] == "Body")
        x, y, w, h = body["rect"]
        self.assertAlmostEqual(w, h, delta=1)
        width, height, pixel = read_png(result["image"])
        self.assertEqual([width, height], result["size"])
        self.assertEqual(pixel(x + w // 2, y + h // 2), (255, 0, 0))
        self.assertEqual(pixel(x + 2, y + 2), (255, 0, 0))
        for outside in ((x - 3, y + h // 2), (x + w + 3, y + h // 2), (x + w // 2, y - 3)):
            self.assertNotEqual(pixel(*outside), (255, 0, 0))

    def test_marks_leave_out_unnamed_nodes_and_take_a_filter(self):
        """A level of tiles made in code was covered in boxes named like @ColorRect@534."""
        (self.game / "tiles.gd").write_text("extends Node2D\n\nfunc _ready() -> void:\n\tfor i in 20:\n"
                                            "\t\tvar tile := ColorRect.new()\n\t\ttile.position = Vector2(20 + i * 24, 100)\n"
                                            "\t\ttile.size = Vector2(16, 16)\n\t\ttile.color = Color.BLUE\n\t\tadd_child(tile)\n")
        (self.game / "tiles.tscn").write_text('[gd_scene format=3]\n\n[ext_resource type="Script" path="res://tiles.gd" id="1"]\n\n'
                                              '[node name="Tiles" type="Node2D"]\nscript = ExtResource("1")\n\n'
                                              '[node name="Player" type="ColorRect" parent="." groups=["heroes"]]\n'
                                              'offset_left = 200.0\noffset_top = 200.0\noffset_right = 216.0\noffset_bottom = 216.0\n')
        self.session.start(draw=DRAW, scene="res://tiles.tscn")
        plain = self.look()
        self.assertNotIn("marked", plain)
        tile = next(item for item in plain["seen"] if item["name"].startswith("@ColorRect@"))
        x, y, w, h = tile["rect"]
        beside_tile = read_png(plain["image"])[2](x - 2, y + h // 2)

        everything = self.look(marks=True)
        self.assertEqual(everything["marked"], 1)  # the player, not the tiles
        self.assertEqual(everything["unmarked"]["count"], 20)
        self.assertIn("--marks ColorRect", everything["unmarked"]["why"])
        self.assertEqual(read_png(everything["image"])[2](x - 2, y + h // 2), beside_tile)  # no box drawn there
        for names, count in (("Player", 1), ("Pla*", 1), ("heroes", 1), ("ColorRect", 21), ("heroes, ColorRect", 21)):
            result = self.look(marks=names)
            self.assertEqual(result["marked"], count, names)
            self.assertNotIn("unmarked", result)
        self.assertNotEqual(read_png(self.look(marks="ColorRect")["image"])[2](x - 2, y + h // 2), beside_tile)
        nothing = self.look(marks="Nope")
        self.assertEqual(nothing["marked"], 0)
        self.assertIn("matched nothing", nothing["note"])

    def test_the_mouse_moves_only_as_told(self):
        """Moving the pointer of the display itself would add movements of the system's own, at times nobody chose."""
        self.session.start(draw=DRAW)
        turned = lambda: self.session.ask({"cmd": "feel", "node": "Main"})["turned"]
        for moves, moved in (("point 100 100, point 300 250, turn 10 -5, wait 100ms", [310, 245]),
                             ("point 300 250, turn 10 -5, wait 100ms", [0, 0])):
            events, ticks = parse_moves(moves)
            before = turned()
            self.session.ask({"cmd": "play", "events": events, "ticks": ticks})
            self.assertEqual([round(a - b, 3) for a, b in zip(turned(), before)], moved)

    def test_zoom_and_off_screen(self):
        self.session.start(draw=DRAW)
        self.assertGreater(self.look(node="Body", marks=True)["zoom"], 1)
        with self.assertRaises(ModotError):
            self.look(node="Nope")
        self.session.ask({"cmd": "do", "name": "leave"})
        self.assertIn("Body", self.look()["off_screen"]["names"])

    def test_film_plays_exactly_and_makes_a_sheet(self):
        self.session.start(draw=DRAW)
        events, ticks = parse_moves("hold right 1s")
        out = self.game.parent / "film.mp4"
        result = film(self.session, {"cmd": "play", "events": events, "ticks": ticks}, 10, out)
        self.assertEqual(result["state"], {"x": 120, "steps": 60})
        self.assertTrue(Path(result["sheet"]).stat().st_size > 0)
        self.assertEqual(result["sheet_seconds"][-1], 1.0)
        self.assertEqual(out.exists(), "video" in result)

    def test_says_what_draws(self):
        self.session.start(draw=DRAW)
        screen = self.session.ask({"cmd": "screen"})
        self.assertTrue(screen["adapter"])
        self.assertIn(screen["renderer"], ["forward_plus", "mobile", "gl_compatibility"])
        self.assertIsInstance(screen["software"], bool)

    @unittest.skipUnless(os.environ.get("MODOT_TEST_GPU"), "set MODOT_TEST_GPU on a computer with a graphics card")
    def test_hidden_drawing_can_use_the_graphics_card(self):
        self.session.start(draw="hidden", renderer="project")
        screen = self.session.ask({"cmd": "screen"})
        self.assertFalse(screen["software"], screen)
        self.assertEqual(screen["renderer"], "forward_plus")
        width, height, pixel = read_png(self.look()["image"])
        self.assertIn((255, 0, 0), {pixel(x, y) for x in range(0, width, 8) for y in range(0, height, 8)})

    def test_pictures_say_when_they_are_not_what_players_see(self):
        self.session.start(draw=DRAW, renderer="compatibility")  # the test game is made for Forward+
        info = self.session.info()
        said = info.get("unlike_player") or info.get("potato")
        self.assertIn("OpenGL", said)
        if info.get("potato"):
            self.assertIn("Potato mode", self.look()["potato"])

    def test_potato_mode_is_light_and_says_so(self):
        self.session.start(draw=DRAW, potato=True)
        self.assertEqual(self.session.ask({"cmd": "screen"})["renderer"], "gl_compatibility")
        for answer in (self.look(), self.session.ask({"cmd": "feel"})):
            self.assertIn("Potato mode, asked for", answer["potato"])

    def test_a_reference_beside_the_shot(self):
        reference = self.game.parent / "gray.png"
        row = b"\0" + bytes([128, 128, 128]) * 8
        chunk = lambda kind, body: struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
        reference.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0))
                              + chunk(b"IDAT", zlib.compress(row * 8)) + chunk(b"IEND", b""))
        self.session.start(draw=DRAW)
        result = self.look(beside=str(reference))
        width, height, _ = read_png(result["beside"]["image"])
        self.assertEqual((width, height), (result["size"][0] + 8 + result["size"][1], result["size"][1]))  # a square beside it
        self.assertEqual(result["beside"]["reference"], {"darkest": 0.5, "brightest": 0.5, "middle": 0.5, "saturation": 0.0})
        shot = result["beside"]["shot"]
        self.assertTrue(all(0 <= value <= 1 for value in shot.values()), shot)
        with self.assertRaisesRegex(ModotError, "can't read"):
            self.look(beside=str(self.game / "main.gd"))

    @unittest.skipUnless(os.environ.get("MODOT_TEST_GPU"), "set MODOT_TEST_GPU on a computer with a graphics card")
    def test_auto_draws_on_the_graphics_card_hidden(self):
        self.session.start(draw="hidden")
        info = self.session.info()
        self.assertEqual((info["screen"]["software"], info["screen"]["renderer"]), (False, "forward_plus"))
        self.assertNotIn("potato", info)
        self.assertNotIn("unlike_player", info)

    def test_profile_measures_frames(self):
        self.session.start(draw=DRAW)
        profile = self.session.ask({"cmd": "play", "ticks": 30, "profile": True})["profile"]
        self.assertGreater(profile["frame_cpu_ms"]["max"], 0)
        self.assertGreaterEqual(profile["draw_calls"]["max"], 1)
        software = self.session.ask({"cmd": "screen"})["software"]
        self.assertEqual("processor" in profile.get("note", ""), software)
        events, ticks = parse_moves("hold right 1s")
        self.assertEqual(self.session.ask({"cmd": "play", "events": events, "ticks": ticks})["state"]["x"], 120)

    def test_without_drawing_it_says_what_to_do(self):
        self.session.start()
        with self.assertRaisesRegex(ModotError, "--draw window"):
            self.look()


# A triangle each: the smallest models Godot imports. glTF with its data inside, and FBX written as text.
TRIANGLE = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
GLTF = json.dumps({
    "asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0, "name": "Crate"}],
    "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
    "buffers": [{"byteLength": 36, "uri": "data:application/octet-stream;base64," + base64.b64encode(TRIANGLE).decode()}],
    "bufferViews": [{"buffer": 0, "byteLength": 36}],
    "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3", "min": [0, 0, 0], "max": [1, 1, 0]}]})
FBX = """; FBX 7.4.0 project file
FBXHeaderExtension:  {
	FBXHeaderVersion: 1003
	FBXVersion: 7400
}
Objects:  {
	Geometry: 1000, "Geometry::Barrel", "Mesh" {
		Vertices: *9 {
			a: 0,0,0,1,0,0,0,1,0
		}
		PolygonVertexIndex: *3 {
			a: 0,1,-3
		}
	}
	Model: 2000, "Model::Barrel", "Mesh" {
		Version: 232
	}
}
Connections:  {
	C: "OO",1000,2000
	C: "OO",2000,0
}
"""
MODELS = """[gd_scene load_steps=3 format=3]

[ext_resource type="PackedScene" path="res://crate.gltf" id="1"]
[ext_resource type="PackedScene" path="res://barrel.fbx" id="2"]

[node name="Models" type="Node3D"]

[node name="Crate" parent="." instance=ExtResource("1")]

[node name="Barrel" parent="." instance=ExtResource("2")]
"""


class ThreeD(unittest.TestCase):
    """Standalone modot plays 3D games with a second, larger Godot, and imports their models."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.game = self.temp / "game3d"
        shutil.copytree(GAME.with_name("game3d"), self.game)
        self.session = Session(self.game, self.temp / "session")
        self.addCleanup(self.session.stop)

    def needs_3d_player(self):
        engine = os.environ.get("MODOT_ENGINE")
        if engine and not os.environ.get("MODOT_GODOT") and not (Path(engine) / f"modot-player3d{EXE}").is_file():
            self.skipTest("this trimmed Godot has no 3D player yet")

    def test_3d_games_get_the_3d_player(self):
        engine = self.temp / "engine"
        engine.mkdir()
        for name in ("player", "player3d"):
            (engine / f"modot-{name}{EXE}").write_text("")
            (engine / f"modot-{name}{EXE}").chmod(0o755)
        flat, models = self.temp / "flat", self.temp / "models"
        shutil.copytree(GAME, flat)
        shutil.copytree(GAME, models)
        (models / "crate.glb").write_bytes(b"")
        with mock.patch.dict(os.environ, MODOT_ENGINE=str(engine), MODOT_GODOT=""):
            self.assertEqual(Path(find_godot()).name, f"modot-player{EXE}")
            self.assertEqual(Path(find_godot(flat)).name, f"modot-player{EXE}")
            self.assertEqual(Path(find_godot(self.game)).name, f"modot-player3d{EXE}")
            self.assertEqual(Path(find_godot(models)).name, f"modot-player3d{EXE}")
            (engine / f"modot-player3d{EXE}").unlink()
            with self.assertRaises(ModotError) as caught:
                find_godot(self.game)
        self.assertEqual(caught.exception.extra, {"uses": ["Node3D"], "files": ["main.gd", "main.tscn"]})

    def test_imports_models_checks_and_plays(self):
        self.needs_3d_player()
        (self.game / "crate.gltf").write_text(GLTF)
        (self.game / "barrel.fbx").write_text(FBX)
        (self.game / "models.tscn").write_text(MODELS)
        self.assertEqual(import_new(self.game), ["barrel.fbx", "crate.gltf"])
        for model in ("crate.gltf", "barrel.fbx"):
            self.assertTrue(list((self.game / ".godot/imported").glob(f"{model}-*.scn")), model)
        result = check(self.game)
        self.assertTrue(result["ok"], result)
        self.session.start()
        self.session.ask({"cmd": "play", "ticks": 60})
        self.assertEqual(self.session.ask({"cmd": "feel", "node": "Main"})["type"], "Node3D")

    @unittest.skipIf(DRAW == "off", "nothing to draw on")
    def test_draws_3d(self):
        self.needs_3d_player()
        self.session.start(draw=DRAW)
        result = self.session.ask({"cmd": "look", "path": str(self.temp / "look.png")})
        width, height, pixel = read_png(result["image"])
        colors = {pixel(x, y) for x in range(0, width, 16) for y in range(0, height, 16)}
        self.assertGreater(len(colors), 3, result)  # the sky, and things in front of it


@unittest.skipIf(DRAW == "off", "nothing to draw on")
class LookIn3D(unittest.TestCase):
    """`look` puts a real box around 3D things, and can see the game from another place for one picture."""
    setUp = ThreeD.setUp

    def look(self, **options):
        return self.session.ask({"cmd": "look", "path": str(self.temp / "look.png"), **options})

    def test_3d_things_have_real_boxes(self):
        ThreeD.needs_3d_player(self)
        self.session.start(draw=DRAW)
        result = self.look()
        seen = {item["name"]: item for item in result["seen"]}
        self.assertEqual(seen["Dull"]["type"], "MeshInstance3D")
        x, y, w, h = seen["Dull"]["rect"]
        self.assertGreater(w, 20, seen)
        self.assertGreater(h, 20, seen)
        self.assertLess(seen["Shiny"]["rect"][0], x)  # left of it, as in the game
        _, _, pixel = read_png(result["image"])
        r, g, b = pixel(x + w // 2, y + h // 2)
        self.assertGreater(g, max(r, b), "the box's middle should be the green box")
        self.assertNotIn("Sun", seen)  # lights light things; they aren't things to see

    def test_the_camera_moves_for_one_picture(self):
        ThreeD.needs_3d_player(self)
        self.session.start(draw=DRAW)
        before = {item["name"]: item["rect"] for item in self.look()["seen"]}
        above = self.look(**{"from": [0, 8, 0.3], "at": [0, 0, 0]})
        self.assertEqual(above["camera"], {"from": [0, 8, 0.3], "at": [0, 0, 0]})
        moved = {item["name"]: item["rect"] for item in above["seen"]}
        self.assertNotEqual(moved["Dull"], before["Dull"])
        aimed = self.look(**{"from": [5, 1, 5], "at": "Black"})
        self.assertEqual(aimed["camera"]["at"], [2, 0, 0])
        x, y, w, h = next(item["rect"] for item in aimed["seen"] if item["name"] == "Black")
        middle = [x + w / 2, y + h / 2]
        self.assertAlmostEqual(middle[0], aimed["size"][0] / 2, delta=aimed["size"][0] / 20)
        self.assertAlmostEqual(middle[1], aimed["size"][1] / 2, delta=aimed["size"][1] / 20)
        after = {item["name"]: item["rect"] for item in self.look()["seen"]}
        self.assertEqual(after, before)  # the game's own camera is back

    def test_moving_the_camera_needs_3d(self):
        game = self.temp / "flat"
        shutil.copytree(GAME, game)
        session = Session(game, self.temp / "flat-session")
        self.addCleanup(session.stop)
        session.start(draw=DRAW)
        with self.assertRaisesRegex(ModotError, "3D camera"):
            session.ask({"cmd": "look", "path": str(self.temp / "flat.png"), "from": [0, 1, 2]})


class CardRenderers(unittest.TestCase):
    """Forward+ and Mobile where the Godot that runs the game has them; OpenGL, and said so, where it hasn't."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)

    def program(self, name, body):
        path = self.temp / name
        path.write_bytes(body)
        return path

    def zipped(self, name, inside, body):
        path = self.temp / name
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr(inside, body)
        return path

    def test_a_program_says_whether_it_has_them(self):
        from modot.platform import CARD_RENDERERS_MARK, card_renderers
        block = 1 << 22
        self.assertFalse(card_renderers(self.program("opengl", b"\x7fELF" + b"x" * 1000)))
        self.assertTrue(card_renderers(self.program("card", b"\x7fELF" + CARD_RENDERERS_MARK + b"x" * 10)))
        # the name across the border of two reads
        self.assertTrue(card_renderers(self.program("across", b"x" * (block - 4) + CARD_RENDERERS_MARK + b"x")))
        self.assertTrue(card_renderers(self.zipped("t3d.zip", "game.exe", b"MZ" + CARD_RENDERERS_MARK)))
        self.assertFalse(card_renderers(self.zipped("t2d.zip", "game", b"\x7fELF" + b"x" * 100)))
        self.assertFalse(card_renderers(self.zipped("odd.zip", "readme.txt", CARD_RENDERERS_MARK)))

    def test_only_a_trimmed_godot_without_them_is_held_to_opengl(self):
        from modot.platform import CARD_RENDERERS_MARK, drawing_options, opengl_only
        old = self.program("modot-player3d", b"\x7fELF" + b"x" * 100)
        new = self.program("modot-player3d-new", b"\x7fELF" + CARD_RENDERERS_MARK)
        opengl = ["--rendering-method", "gl_compatibility", "--rendering-driver", "opengl3"]
        with mock.patch.dict(os.environ, MODOT_ENGINE=str(self.temp), MODOT_GODOT=""):
            self.assertTrue(opengl_only(old))
            self.assertFalse(opengl_only(new))
            self.assertEqual(drawing_options("hidden", "auto", old)[-4:], opengl)
            self.assertNotIn("gl_compatibility", drawing_options("hidden", "auto", new))
            self.assertEqual(drawing_options("hidden", "compatibility", new)[-4:], opengl)
            self.assertEqual(drawing_options("off", "auto", old), ["--headless"])
        with mock.patch.dict(os.environ, MODOT_ENGINE="", MODOT_GODOT=str(old)):
            self.assertFalse(opengl_only(old))  # a full Godot has every renderer

    @unittest.skipIf(DRAW == "off", "nothing to draw on")
    def test_a_3d_game_is_drawn_with_its_own_renderer_or_says_which(self):
        from modot.platform import RENDERERS, card_renderers
        ThreeD.needs_3d_player(self)
        game = self.temp / "game3d"
        shutil.copytree(GAME.with_name("game3d"), game)
        session = Session(game, self.temp / "session")
        self.addCleanup(session.stop)
        info = session.start(draw=DRAW)
        used = info["screen"]["renderer"]
        if used == "forward_plus":  # as the game asks for (Godot's default)
            self.assertNotIn("unlike_player", info)
        else:
            said = info.get("unlike_player") or info.get("potato")
            self.assertIn(RENDERERS[used], said, info)
        trimmed = os.environ.get("MODOT_ENGINE") and not os.environ.get("MODOT_GODOT")
        if trimmed and not card_renderers(find_godot(game)):
            self.assertEqual(used, "gl_compatibility")
            self.assertIn("has OpenGL only", info.get("unlike_player") or info["potato"])
        elif os.environ.get("MODOT_TEST_GPU"):
            self.assertEqual(used, "forward_plus", info)


# A made-up crate written as a sculta script, and a made-up tetrahedron as an ASCII STL.
CRATE_SCRIPT = """# a crate with a lid
crate = box(1, 1, 0.8) | bevel(vertical, 0.05) | mat("wood", color=(0.6, 0.4, 0.2))
lid = box(1.1, 1.1, 0.1, z0=0.8) | mat("lid", color=(0.5, 0.3, 0.1))
"""
TETRA_STL = "solid tetra\n" + "".join(
    f"facet normal 0 0 0\nouter loop\n" + "".join(f"vertex {x} {y} {z}\n" for x, y, z in face) + "endloop\nendfacet\n"
    for face in (((0, 0, 0), (0, 1, 0), (1, 0, 0)), ((0, 0, 0), (1, 0, 0), (0, 0, 1)),
                 ((0, 0, 0), (0, 0, 1), (0, 1, 0)), ((1, 0, 0), (0, 1, 0), (0, 0, 1)))) + "endsolid tetra\n"


class ModelsThroughSculta(unittest.TestCase):
    """Models Godot can't import, and models written as scripts, become .glb files through sculta when it's installed,
    and are named, never left out in silence, when it isn't. (ScultaKeptToTheProject has when they may be converted.)"""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.game = Path(temp.name) / "game"
        shutil.copytree(GAME, self.game)
        (self.game / "models").mkdir()
        (self.game / "models/crate.sculta").write_text(CRATE_SCRIPT)
        (self.game / "models/tetra.stl").write_text(TETRA_STL)

    def needs_sculta(self):
        from modot.platform import find_sculta
        if not find_sculta():
            self.skipTest("sculta isn't installed (https://github.com/wrong-nebula/sculta); set MODOT_SCULTA or put it on PATH")

    def test_without_sculta_they_are_named(self):
        with mock.patch("modot.ready.find_sculta", return_value=None):
            result = import_now(self.game, trust_models=True)
        self.assertEqual(result["needs_sculta"]["files"], ["models/crate.sculta", "models/tetra.stl"])
        self.assertIn("https://github.com/wrong-nebula/sculta", result["needs_sculta"]["how"])
        self.assertIs(result["ok"], True)  # like art Godot has no importer for: named, and the rest goes on
        self.assertFalse(list(self.game.rglob("*.glb")))

    def test_a_script_and_a_model_become_glb_and_are_imported(self):
        self.needs_sculta()
        result = import_now(self.game, trust_models=True)
        self.assertIs(result["ok"], True, result)
        self.assertEqual(result["converted"], [{"file": "models/crate.sculta", "into": "models/crate.sculta.glb"},
                                               {"file": "models/tetra.stl", "into": "models/tetra.stl.glb"}])
        self.assertRegex(result["sculta"], r"^\d+\.\d+")
        self.assertEqual(result["imported"], 2)
        for name in ("crate.sculta.glb", "tetra.stl.glb"):
            note = (self.game / "models" / (name + ".import")).read_text()
            self.assertNotIn("valid=false", note)
        self.assertNotIn("converted", import_now(self.game, trust_models=True))  # made already, and not changed since
        # The same input gives the same .glb: made again, and made in another folder.
        made = {name: hashlib.sha256((self.game / "models" / name).read_bytes()).hexdigest()
                for name in ("crate.sculta.glb", "tetra.stl.glb")}
        other = self.game.parent / "other"
        shutil.copytree(self.game / "models", other / "models")
        for glb in other.rglob("*.glb*"):
            glb.unlink()
        (other / "project.godot").write_text("")
        ready.convert_models(other, trust=True)
        ready.convert_models(self.game, everything=True, trust=True)
        for name, digest in made.items():
            self.assertEqual(hashlib.sha256((self.game / "models" / name).read_bytes()).hexdigest(), digest, name)
            self.assertEqual(hashlib.sha256((other / "models" / name).read_bytes()).hexdigest(), digest, name)

    def test_a_script_that_fails_says_why_and_reads_only_its_project(self):
        self.needs_sculta()
        (self.game / "models/broken.sculta").write_text("crate = box(1,\n")
        outside = self.game.parent / "outside.stl"
        outside.write_text(TETRA_STL)
        (self.game / "models/reaching.sculta").write_text(f'thing = load("{outside.as_posix()}")\n')
        result = import_now(self.game, trust_models=True)
        self.assertIs(result["ok"], False)
        failed = {item["file"]: item["error"] for item in result["failed"]}
        self.assertEqual(sorted(failed), ["models/broken.sculta", "models/reaching.sculta"])
        self.assertIn("line 2", failed["models/broken.sculta"])
        self.assertTrue(failed["models/reaching.sculta"])
        self.assertFalse((self.game / "models/broken.sculta.glb").exists())
        self.assertFalse((self.game / "models/reaching.sculta.glb").exists())
        self.assertFalse([f for f in (self.game / "models").iterdir() if f.name.startswith(".")])

    def test_a_changed_script_is_made_again_before_a_game_starts(self):
        self.needs_sculta()
        def modot(*words):
            done = subprocess.run([sys.executable, "-m", "modot", *words, "-p", str(self.game)],
                                  capture_output=True, text=True, encoding="utf-8", cwd=GAME.parent.parent)
            return json.loads(done.stdout)
        modot("import")
        before = (self.game / "models/crate.sculta.glb").read_bytes()
        script = self.game / "models/crate.sculta"
        script.write_text(CRATE_SCRIPT.replace("box(1, 1, 0.8)", "box(1, 1, 1.2)"))
        later = time.time() + 2
        os.utime(script, (later, later))
        answer = modot("check")
        self.assertEqual(answer["models"]["converted"], [{"file": "models/crate.sculta", "into": "models/crate.sculta.glb"}])
        self.assertNotEqual((self.game / "models/crate.sculta.glb").read_bytes(), before)


def find_sculta_here():
    from modot.platform import find_sculta
    return find_sculta()


class ScultaKeptToTheProject(unittest.TestCase):
    """sculta is a program from outside the project, run only as one: never one the project brought along, never
    writing through a link, and kept to the project by bwrap, or converting models only when trusted."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.game = self.root / "game"
        (self.game / "models").mkdir(parents=True)
        (self.game / "project.godot").write_text("")

    def fake_program(self, folder):
        folder.mkdir(parents=True, exist_ok=True)
        program = folder / ("sculta.exe" if sys.platform == "win32" else "sculta")
        program.write_text("#!/bin/sh\necho sculta 9.9.9\n")
        program.chmod(0o755)
        return program

    def test_sculta_is_never_taken_from_here_or_the_project(self):
        from modot import platform as where
        nowhere = self.root / "empty"
        with mock.patch.object(where, "data_folder", return_value=nowhere), \
                mock.patch.dict(os.environ, {"MODOT_SCULTA": ""}):
            with mock.patch.dict(os.environ, {"MODOT_SCULTA": "tools/sculta"}):
                with self.assertRaises(ModotError) as caught:
                    where.find_sculta(self.game)
                self.assertIn("full path", str(caught.exception))
            self.fake_program(self.game / "tools")
            with mock.patch.dict(os.environ, {"PATH": str(self.game / "tools")}):
                self.assertIsNone(where.find_sculta(self.game))  # brought along by the project
            here = self.root / "here"
            self.fake_program(here)
            before = os.getcwd()
            os.chdir(here)
            self.addCleanup(os.chdir, before)
            for path in (os.curdir, str(here)):  # the current folder, named or not, or by Windows' own habit
                with mock.patch.dict(os.environ, {"PATH": path}):
                    self.assertIsNone(where.find_sculta(self.game), path)
            installed = self.fake_program(self.root / "installed")
            with mock.patch.dict(os.environ, {"PATH": os.pathsep.join([os.curdir, str(installed.parent)])}):
                found = where.find_sculta(self.game)
            self.assertTrue(os.path.isabs(found), found)
            self.assertEqual(Path(found).resolve(), installed.resolve())

    def test_bwrap_is_never_one_the_project_brought_along(self):
        from modot import platform as where
        name = "bwrap.exe" if sys.platform == "win32" else "bwrap"
        for folder in (self.game / "tools", self.root / "here/tools"):
            folder.mkdir(parents=True)
            (folder / name).write_text("#!/bin/sh\nexit 0\n")
            (folder / name).chmod(0o755)
        before = os.getcwd()
        os.chdir(self.root / "here")
        self.addCleanup(os.chdir, before)
        for path in (str(self.game / "tools"), "tools", os.pathsep.join(["tools", str(self.game / "tools")])):
            with mock.patch.dict(os.environ, {"PATH": path}):
                self.assertIsNone(where.find_program("bwrap", self.game), path)
                if sys.platform.startswith("linux"):
                    ready._bwrap_found.clear()
                    self.assertIsNone(ready.bwrap(self.game), path)  # so models aren't converted on their own
        # one installed elsewhere is taken, and each project is asked about once
        installed = self.root / "installed"
        installed.mkdir()
        (installed / name).write_text("#!/bin/sh\nexit 0\n")
        (installed / name).chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": os.pathsep.join(["tools", str(self.game / "tools"), str(installed)])}):
            self.assertEqual(Path(where.find_program("bwrap", self.game)).resolve(), (installed / name).resolve())
        ready._bwrap_found.clear()

    def recorded(self, jail, trust=False):
        """convert_models with a made-up sculta that writes what it is asked to; returns its answer and the commands."""
        asked = []

        def run(command, **kwargs):
            asked.append(list(command))
            if "--version" in command:
                return subprocess.CompletedProcess(command, 0, "sculta 9.9.9\n", "")
            out = command[command.index("--out") + 1] if "--out" in command else command[-1]
            Path(out).write_bytes(b"glTF made up")
            return subprocess.CompletedProcess(command, 0, "{}", "")
        (self.game / "models/crate.sculta").write_text(CRATE_SCRIPT)
        (self.game / "models/tetra.stl").write_text(TETRA_STL)
        with mock.patch("modot.ready.find_sculta", return_value="/opt/sculta/sculta"), \
                mock.patch("modot.ready.bwrap", return_value=jail), mock.patch("modot.ready.subprocess.run", run):
            result = ready.convert_models(self.game, trust=trust)
        return result, asked

    def test_without_bwrap_and_without_the_flag_no_model_is_converted(self):
        result, asked = self.recorded(None)
        self.assertEqual(result["needs_trust"], ["models/tetra.stl"])
        self.assertEqual(ready.needs_trust(result["needs_trust"]),
                         "converting models/tetra.stl needs sculta confined (bwrap on Linux); "
                         "run `modot import --trust-models` to convert anyway")
        self.assertFalse(any("convert" in command for command in asked))
        self.assertFalse((self.game / "models/tetra.stl.glb").exists())
        # a script still runs, with no files at all
        self.assertEqual([item["file"] for item in result["converted"]], ["models/crate.sculta"])
        script = [command for command in asked if "eval" in command][0]
        self.assertIn("--no-fs", script)
        self.assertNotIn("--fs-root", script)

    def test_with_the_flag_it_converts(self):
        result, asked = self.recorded(None, trust=True)
        self.assertEqual(result["needs_trust"], [])
        self.assertEqual(sorted(item["file"] for item in result["converted"]), ["models/crate.sculta", "models/tetra.stl"])
        self.assertTrue(any("convert" in command for command in asked))
        self.assertIn("--fs-root", [command for command in asked if "eval" in command][0])
        self.assertEqual((self.game / "models/tetra.stl.glb").read_bytes(), b"glTF made up")

    def test_with_bwrap_every_conversion_is_confined(self):
        result, asked = self.recorded("/usr/bin/bwrap")
        self.assertEqual(sorted(item["file"] for item in result["converted"]), ["models/crate.sculta", "models/tetra.stl"])
        for command in asked:
            if "--version" in command:
                continue
            self.assertEqual(command[0], "/usr/bin/bwrap")
            project = str(self.game.resolve())
            self.assertIn(["--ro-bind", project, project], [command[i:i + 3] for i in range(len(command))])
            self.assertIn("--unshare-all", command)
            self.assertNotIn(str(Path.home()), [command[i + 1] for i, word in enumerate(command) if word.endswith("bind")])

    @unittest.skipUnless(sys.platform.startswith("linux"), "bwrap is for Linux")
    def test_under_bwrap_nothing_outside_the_project_is_read_or_written(self):
        if not ready.bwrap(self.game):
            if os.environ.get("MODOT_TEST_BWRAP"):
                found = shutil.which("bwrap")
                said = found and subprocess.run(ready.sandboxed(found, "/usr/bin/true", self.root, self.root, ["true"]),
                                                capture_output=True, text=True, timeout=30).stderr.strip()
                self.fail(f"MODOT_TEST_BWRAP is set, but bwrap can't confine a program here: {said or 'no bwrap'}")
            self.skipTest("bwrap isn't installed, or can't confine a program here")
        secret = self.root / "secret.txt"
        secret.write_text("not for the model")
        (self.game / "models/inside.txt").write_text("in the project")
        folder = Path(tempfile.mkdtemp(prefix=".modot-", dir=self.game / "models"))
        self.addCleanup(shutil.rmtree, folder, True)
        def inside(script):
            command = ready.sandboxed(ready.bwrap(self.game), "/bin/sh", self.game, folder, ["sh", "-c", script])
            return subprocess.run(command, capture_output=True, text=True, timeout=30)
        self.assertEqual(inside(f"cat '{self.game.resolve()}/models/inside.txt'").stdout, "in the project")
        for script in (f"cat '{secret.resolve()}'", "cat /etc/hostname", f"ls '{Path.home()}'",
                       f"echo x > '{self.game.resolve()}/models/written.txt'"):
            done = inside(script)
            self.assertNotEqual(done.returncode, 0, script)
            self.assertNotIn("not for the model", done.stdout)
        self.assertFalse((self.game / "models/written.txt").exists())
        self.assertEqual(inside(f"echo made > '{folder.resolve()}/out.glb' && cat '{folder.resolve()}/out.glb'").stdout, "made\n")
        # and a model that names the planted file gets nothing of it
        if not find_sculta_here():
            return
        (self.game / "models/ref.usda").write_text(f'#usda 1.0\n(\n    subLayers = [@{secret.resolve().as_posix()}@]\n)\n')
        result = ready.convert_models(self.game)
        made = self.game / "models/ref.usda.glb"
        self.assertFalse(made.exists() and b"not for the model" in made.read_bytes(), result)

    @unittest.skipIf(sys.platform == "win32", "making links needs more rights on Windows")
    def test_the_glb_is_made_in_a_folder_of_its_own_and_never_through_a_link(self):
        from modot.platform import find_sculta
        if not find_sculta():
            self.skipTest("sculta isn't installed (https://github.com/wrong-nebula/sculta); set MODOT_SCULTA or put it on PATH")
        (self.game / "models/crate.sculta").write_text(CRATE_SCRIPT)
        kept = {name: self.root / name for name in ("first", "second")}
        for name, path in kept.items():
            path.write_text("someone's file")
        (self.game / "models/.crate.sculta.glb").symlink_to(kept["first"])  # where it was written before
        (self.game / "models/crate.sculta.glb").symlink_to(kept["second"])
        os.utime(self.game / "models/crate.sculta.glb", (0, 0), follow_symlinks=False)
        result = ready.convert_models(self.game)
        self.assertEqual(result["failed"], [])
        self.assertEqual([item["file"] for item in result["converted"]], ["models/crate.sculta"])
        for path in kept.values():
            self.assertEqual(path.read_text(), "someone's file")
        made = self.game / "models/crate.sculta.glb"
        self.assertFalse(made.is_symlink())
        self.assertEqual(made.read_bytes()[:4], b"glTF")
        self.assertFalse(list((self.game / "models").glob(".modot-*")))


class Versions(unittest.TestCase):
    def say_version(self):
        out = io.StringIO()
        with mock.patch("sys.stdout", out), self.assertRaises(SystemExit):
            build_parser().parse_args(["--version"])
        return out.getvalue().strip()

    def test_version_says_which_modot_and_which_godot(self):
        godot = find_godot()
        made = subprocess.run([godot, "--version"], capture_output=True, text=True).stdout.strip().splitlines()[-1]
        from modot import __version__, cli
        with mock.patch.dict(os.environ, MODOT_GODOT=godot, MODOT_ENGINE=""):
            self.assertEqual(self.say_version(), f"modot {__version__}, add-on, with Godot {made} ({godot})")
        with mock.patch.dict(os.environ, MODOT_GODOT=""), mock.patch.object(cli, "engine_folder", lambda: Path("engine")), \
                mock.patch.object(cli, "find_godot", lambda: godot):
            self.assertEqual(self.say_version(), f"modot {__version__}, standalone, with its own Godot {made}")
        with mock.patch.dict(os.environ, MODOT_GODOT="", MODOT_ENGINE=""), \
                mock.patch.object(cli, "find_godot", mock.Mock(side_effect=ModotError("Godot not found."))):
            self.assertIn("add-on, with no Godot found", self.say_version())


class Installing(unittest.TestCase):
    """One line installs standalone modot, checks it against SHA256SUMS.txt and, with gh, its attestation; run
    again, it updates. Anything doubtful leaves the old version as it was."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.served = self.temp / "github"  # stands in for https://github.com
        import functools
        import http.server
        import threading
        test = self

        class Quiet(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def send_head(self):
                # github.com/.../releases/latest leads to the latest release's page, which names its tag
                if self.path.rstrip("/") == "/deucebucket/modot/releases/latest" and test.latest:
                    self.send_response(302)
                    self.send_header("Location", f"/deucebucket/modot/releases/tag/{test.latest}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return None
                return super().send_head()

        handler = functools.partial(Quiet, directory=str(self.served))
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.github = f"http://127.0.0.1:{server.server_address[1]}"
        self.latest = None
        machine = platform.machine().lower()
        self.system = {("linux", "x86_64"): "linux-x86_64", ("linux", "aarch64"): "linux-arm64",
                       ("darwin", "arm64"): "macos-arm64", ("win32", "amd64"): "windows-x86_64"}.get((sys.platform, machine))
        if not self.system:
            self.skipTest(f"no standalone version for {sys.platform} {machine}")
        self.name = f"modot-standalone-{self.system}"
        self.home = self.temp / "home"
        self.home.mkdir()
        # A made-up gh: signed in, the latest release is $FAKE_TAG, attestations hold unless $FAKE_ATTEST is "no".
        self.gh = self.temp / ("gh.cmd" if sys.platform == "win32" else "gh")
        self.asked_gh = self.temp / "asked"
        if sys.platform == "win32":
            self.gh.write_text(
                "@echo off\r\necho %*>> \"%FAKE_ASKED%\"\r\n"
                "if \"%1\"==\"release\" echo %FAKE_TAG%\r\n"
                "if \"%1\"==\"attestation\" if \"%FAKE_ATTEST%\"==\"no\" (echo no attestations found & exit /b 1)\r\n"
                "exit /b 0\r\n")
        else:
            self.gh.write_text(
                '#!/bin/sh\necho "$*" >> "$FAKE_ASKED"\n'
                'case "$1" in\n  release) echo "$FAKE_TAG" ;;\n'
                '  attestation) [ "$FAKE_ATTEST" != no ] || { echo "no attestations found"; exit 1; } ;;\nesac\n')
            self.gh.chmod(0o755)

    def publish(self, tag, says, sums=None):
        """A made-up release `tag`, also the latest, whose modot answers --version with `says`."""
        folder = self.temp / "pack" / self.name
        shutil.rmtree(folder.parent, ignore_errors=True)
        folder.mkdir(parents=True)
        if sys.platform == "win32":
            made = self.temp / f"{self.name}.zip"
            shutil.copy(sys.executable, folder / "modot.exe")  # answers --version with Python's own
            shutil.make_archive(str(made.with_suffix("")), "zip", folder.parent, self.name)
        else:
            made = self.temp / f"{self.name}.tar.gz"
            (folder / "modot").write_text(f"#!/bin/sh\necho '{says}'\n")
            (folder / "modot").chmod(0o755)
            subprocess.run(["tar", "-czf", str(made), "-C", str(folder.parent), self.name], check=True)
        digest = sums or hashlib.sha256(made.read_bytes()).hexdigest()
        release = self.served / "deucebucket/modot/releases/download" / tag
        release.mkdir(parents=True, exist_ok=True)
        shutil.copy(made, release / made.name)
        (release / "SHA256SUMS.txt").write_text(f"{'0' * 64}  other.zip\n{digest}  {made.name}\n")
        page = self.served / "deucebucket/modot/releases/tag" / tag
        page.mkdir(parents=True, exist_ok=True)
        (page / "index.html").write_text("a release")
        self.latest = tag

    def install(self, gh=None, tag="", attest="yes", *words):
        script = Path(__file__).parent.parent / ("install.ps1" if sys.platform == "win32" else "install.sh")
        env = {**os.environ, "MODOT_GITHUB": self.github, "HOME": str(self.home), "MODOT_GH": str(gh or self.temp / "no-gh"),
               "FAKE_TAG": tag, "FAKE_ATTEST": attest, "FAKE_ASKED": str(self.asked_gh)}
        if sys.platform == "win32":
            env.update(MODOT_HOME=str(self.home), MODOT_NO_PATH="1")
            command = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), *words]
        else:
            env.update(XDG_DATA_HOME=str(self.home / "data"), MODOT_BIN=str(self.home / "bin"))
            command = ["sh", str(script), *words]
        done = subprocess.run(command, env=env, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        return done.returncode, " ".join((done.stdout + done.stderr).split())  # PowerShell wraps its errors at 80

    def installed(self):
        if sys.platform == "win32":
            return self.home / self.name / "modot.exe"
        return self.home / "data" / self.name / "modot"

    def refused(self, said, why, before):
        self.assertIn(why, said)
        self.assertIn("Nothing was installed", said)
        self.assertEqual(self.installed().read_bytes(), before)  # the old version is as it was
        self.assertEqual([p.name for p in self.installed().parent.parent.iterdir() if p.name.startswith(".modot")], [])

    def test_installs_updates_and_refuses_a_changed_download(self):
        self.publish("v1.0.0", "modot 1.0.0, standalone")
        code, said = self.install()
        self.assertEqual(code, 0, said)
        self.assertIn("Installed:", said)
        self.assertIn("Checked: checksum only; install gh (https://cli.github.com) to check who made it", said)
        if sys.platform != "win32":
            self.assertIn("modot 1.0.0, standalone", said)
            self.assertEqual((self.home / "bin/modot").resolve(), self.installed().resolve())
        code, said = self.install()
        self.assertEqual(code, 0, said)
        self.assertIn("Already the latest", said)
        if sys.platform != "win32":
            self.publish("v1.1.0", "modot 1.1.0, standalone")
            code, said = self.install()
            self.assertEqual(code, 0, said)
            self.assertIn("Updated: modot 1.0.0, standalone", said)
            self.assertIn("to: modot 1.1.0, standalone", said)
        before = self.installed().read_bytes()
        self.publish("v1.2.0", "modot 6.6.6, changed on the way", sums="1" * 64)
        code, said = self.install()
        self.assertNotEqual(code, 0, said)
        self.refused(said, "doesn't match SHA256SUMS.txt", before)

    def test_with_gh_the_attestation_must_hold(self):
        self.publish("v1.0.0", "modot 1.0.0, standalone")
        code, said = self.install(self.gh, "v1.0.0")
        self.assertEqual(code, 0, said)
        self.assertIn("Checked: checksum and attestation of deucebucket/modot's release workflow for v1.0.0", said)
        asked = self.asked_gh.read_text()
        self.assertIn("release view --repo deucebucket/modot", asked)
        self.assertIn("--repo deucebucket/modot --signer-workflow deucebucket/modot/.github/workflows/engine.yml "
                      "--source-ref refs/tags/v1.0.0 --deny-self-hosted-runners", asked)
        # A download whose sums were changed along with it has no attestation from the release workflow.
        before = self.installed().read_bytes()
        self.publish("v1.1.0", "modot 6.6.6, swapped with its sums")
        code, said = self.install(self.gh, "v1.1.0", attest="no")
        self.assertNotEqual(code, 0, said)
        self.refused(said, "has no valid attestation from deucebucket/modot's release workflow for v1.1.0", before)
        # A release from before attestations installs only with the digest the installer knows for it: a made-up
        # v0.5.0, even with sums that match, is refused.
        self.publish("v0.5.0", "modot 0.5.0, made up")
        code, said = self.install(self.gh, "v0.5.0", attest="no")
        self.assertNotEqual(code, 0, said)
        self.refused(said, "of v0.5.0 doesn't have the digest this installer knows for it", before)

    def test_without_gh_the_tag_is_known_first_and_old_releases_are_pinned(self):
        self.publish("v1.0.0", "modot 1.0.0, standalone")
        self.assertEqual(self.install()[0], 0)
        before = self.installed().read_bytes()
        # The latest release says it is v0.5.0, sums and all: without gh too, only the known digest will do.
        self.publish("v0.5.0", "modot 0.5.0, made up")
        code, said = self.install()
        self.assertNotEqual(code, 0, said)
        self.refused(said, "of v0.5.0 doesn't have the digest this installer knows for it", before)
        # No tag, no install.
        self.latest = None
        code, said = self.install()
        self.assertNotEqual(code, 0, said)
        self.refused(said, "Could not find which release is the latest", before)

    @unittest.skipIf(sys.platform == "win32", "the made-up modot.exe can't say a version of its own")
    def test_an_older_version_only_when_asked(self):
        self.publish("v1.1.0", "modot 1.1.0, standalone")
        self.assertEqual(self.install(self.gh, "v1.1.0")[0], 0)
        before = self.installed().read_bytes()
        self.publish("v1.0.0", "modot 1.0.0, standalone")
        code, said = self.install(self.gh, "v1.0.0")
        self.assertNotEqual(code, 0, said)
        self.refused(said, "offers modot 1.0.0, older than the 1.1.0 installed", before)
        self.assertIn("--allow-older", said)
        code, said = self.install(self.gh, "v1.0.0", "yes", "--allow-older")
        self.assertEqual(code, 0, said)
        self.assertIn("to: modot 1.0.0, standalone", said)
        self.publish("v1.10.0", "modot 1.10.0, standalone")  # numbers, not letters: 10 is after 1
        code, said = self.install(self.gh, "v1.10.0")
        self.assertEqual(code, 0, said)


class Renderers(unittest.TestCase):
    """The same 3D scene drawn hidden and in a window on the same graphics card must look the same."""

    def setUp(self):
        ThreeD.needs_3d_player(self)
        if not os.environ.get("MODOT_TEST_GPU") or not find_xvfb():
            self.skipTest("needs a graphics card (MODOT_TEST_GPU) and Xvfb, so no comparison was made")
        if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            self.skipTest("needs a screen for the window, so no comparison was made")
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.game = Path(temp.name) / "game3d"
        shutil.copytree(GAME.with_name("game3d"), self.game)
        import_new(self.game)

    def picture(self, draw):
        session = Session(self.game, self.game.parent / draw)
        self.addCleanup(session.stop)
        session.start(draw=draw)
        self.assertFalse(session.info()["screen"]["software"], session.info()["screen"])
        result = session.ask({"cmd": "look", "path": str(self.game.parent / f"{draw}.png"), "beside": ""})
        session.stop()
        return result

    def test_hidden_and_window_agree(self):
        hidden, window = self.picture("hidden"), self.picture("window")
        compared = {"hidden": hidden["image"], "window": window["image"]}
        _, _, one = read_png(hidden["image"])
        width, height, other = read_png(window["image"])
        self.assertEqual(hidden["size"], window["size"], compared)
        far = sum(max(abs(a - b) for a, b in zip(one(x, y), other(x, y))) > 24
                  for x in range(0, width, 16) for y in range(0, height, 16))
        self.assertLess(far / ((width // 16 + 1) * (height // 16 + 1)), 0.02, compared)


def tiny_program(extra=None):
    """A Windows program (PE32+) with one section and one resource, a manifest, for tests of the resource writer."""
    resources = icons._Resources()
    resources.put(24, 1, 0x409, b"<assembly/>")
    resources.put(14, "GODOT_ICON", 0x409, b"old icon")
    resources.put(3, 1, 0x409, b"old picture")
    rsrc_rva, text_rva = 0x2000, 0x1000
    body = resources.build(rsrc_rva)
    headers = bytearray(0x400)
    headers[:2] = b"MZ"
    struct.pack_into("<I", headers, 0x3C, 0x80)
    pe = 0x80
    headers[pe:pe + 4] = b"PE\0\0"
    struct.pack_into("<HHIIIHH", headers, pe + 4, 0x8664, 2, 0, 0, 0, 240, 0x22)
    opt = pe + 24
    struct.pack_into("<H", headers, opt, 0x20B)
    struct.pack_into("<II", headers, opt + 32, 0x1000, 0x200)  # section and file alignment
    struct.pack_into("<I", headers, opt + 56, 0x3000)  # size of image
    struct.pack_into("<I", headers, opt + 60, 0x400)
    struct.pack_into("<I", headers, opt + 108, 16)
    struct.pack_into("<II", headers, opt + 112 + 16, rsrc_rva, len(body))
    table = opt + 240
    struct.pack_into("<8sIIIIIIHHI", headers, table, b".text", 0x10, text_rva, 0x200, 0x400, 0, 0, 0, 0, 0x60000020)
    struct.pack_into("<8sIIIIIIHHI", headers, table + 40, b".rsrc", len(body), rsrc_rva, -(-len(body) // 0x200) * 0x200, 0x600, 0, 0, 0, 0, 0x40000040)
    text = b"\xc3" + b"\0" * 0x1FF
    return bytes(headers) + text + body + b"\0" * (-len(body) % 0x200)


def version_strings(data):
    """Reads a version resource the way Windows does, so a wrong length shows: (fixed info, {key: text})."""
    def node(at, end):
        length, value_length, kind = struct.unpack_from("<HHH", data, at)
        assert at + length <= end, ("a block is longer than the one that holds it", at, length, end)
        key_end = at + 6
        while data[key_end:key_end + 2] != b"\0\0":
            key_end += 2
        key = data[at + 6:key_end].decode("utf-16-le")
        start = (key_end + 2 + 3) // 4 * 4
        return key, value_length, kind, start, at + length

    def children(start, end):
        found = {}
        at = start
        while at < end:
            key, value_length, kind, begin, stop = node(at, end)
            if kind == 1:
                found[key] = data[begin:begin + value_length * 2].decode("utf-16-le").rstrip("\0")
            else:
                found[key] = children((begin + value_length + 3) // 4 * 4, stop)
            at = (stop + 3) // 4 * 4
        return found
    key, value_length, kind, start, end = node(0, len(data))
    assert key == "VS_VERSION_INFO" and value_length == 52, (key, value_length)
    return struct.unpack_from("<13I", data, start), children((start + 52 + 3) // 4 * 4, end)


class Looks(unittest.TestCase):
    """The game's own icon and version in the files of a build."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.pictures = {size: bytes([(size * 7 + i * 13) % 256 for i in range(size * size * 4)]) for size in icons.SIZES}

    def stub(self, system, program=b"program"):
        archive = self.temp / f"{system}.zip"
        with zipfile.ZipFile(archive, "w") as out:
            out.writestr("game.exe" if system == "windows" else "game", program)
        return archive

    def assemble(self, system, **look):
        old = package.PACKING
        package.PACKING = zipfile.ZIP_STORED
        self.addCleanup(setattr, package, "PACKING", old)
        pack = self.temp / "g.pck"
        pack.write_bytes(b"GDPC")
        notes = []
        return package.assemble(system, "My Game", "1.2.3", pack, self.temp / "out", zipped=self.stub(
            system, tiny_program() if system == "windows" else b"program"), look=look, notes=notes) + (notes,)

    def test_version_numbers(self):
        self.assertEqual(icons.version_numbers("1.2.3"), (1, 2, 3, 0))
        self.assertEqual(icons.version_numbers("v2-beta"), (2, 0, 0, 0))
        self.assertEqual(icons.version_numbers("none"), (0, 0, 0, 0))
        self.assertEqual(icons.version_numbers("1.2.3.4.5"), (1, 2, 3, 4))
        self.assertEqual(icons.version_numbers("99999"), (65535, 0, 0, 0))

    def test_an_ico_file_holds_every_size(self):
        data = icons.ico(self.pictures)
        reserved, kind, count = struct.unpack_from("<HHH", data)
        self.assertEqual((reserved, kind, count), (0, 1, 6))  # 16 to 256; 512 is too big for an icon
        sizes = []
        for i in range(count):
            width, height, _, _, planes, bits, size, at = struct.unpack_from("<BBBBHHII", data, 6 + 16 * i)
            sizes.append(width or 256)
            picture = data[at:at + size]
            self.assertEqual(len(picture), size)
            if width:
                self.assertEqual(struct.unpack_from("<I", picture)[0], 40)  # a bitmap
            else:
                self.assertEqual(picture[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(sizes, [16, 32, 48, 64, 128, 256])

    def test_a_bitmap_is_upside_down_blue_first_with_a_mask(self):
        data = icons.dib(2, bytes([255, 0, 0, 255, 0, 255, 0, 255, 0, 0, 255, 255, 9, 9, 9, 0]))
        header = struct.unpack_from("<IiiHH", data)
        self.assertEqual(header, (40, 2, 4, 1, 32))  # the height counts the mask too
        pixels = data[40:40 + 16]
        self.assertEqual(pixels[:4], bytes([255, 0, 0, 255]))  # the bottom row first: the RGBA pixel (0, 0, 255, 255) as blue, green, red, alpha
        self.assertEqual(len(data), 40 + 16 + 2 * 4)  # a mask row is 4 bytes

    def test_an_icns_file_holds_pngs_by_size(self):
        data = icons.icns(self.pictures)
        self.assertEqual(data[:4], b"icns")
        self.assertEqual(struct.unpack_from(">I", data, 4)[0], len(data))
        at, kinds = 8, []
        while at < len(data):
            kind, size = struct.unpack_from(">4sI", data, at)
            self.assertEqual(data[at + 8:at + 16], b"\x89PNG\r\n\x1a\n")
            kinds.append(kind)
            at += size
        self.assertEqual(kinds, [b"icp4", b"icp5", b"icp6", b"ic07", b"ic08", b"ic09"])

    def test_a_png_reads_back(self):
        picture = self.temp / "p.png"
        picture.write_bytes(icons.png(16, self.pictures[16]))
        self.assertEqual(web.colours(picture), len({self.pictures[16][i:i + 4] for i in range(0, 1024, 4)}))

    def test_the_version_resource_is_one_well_formed_block(self):
        data = icons.version_resource("My Game", "1.2.3", "A game", "My Game.exe")
        fixed, strings = version_strings(data)
        self.assertEqual(fixed[0], 0xFEEF04BD)
        self.assertEqual((fixed[2], fixed[3]), ((1 << 16) | 2, 3 << 16))
        table = strings["StringFileInfo"]["040904B0"]
        self.assertEqual(table["ProductName"], "My Game")
        self.assertEqual(table["FileVersion"], "1.2.3")
        self.assertEqual(table["FileDescription"], "A game")
        self.assertEqual(table["OriginalFilename"], "My Game.exe")
        self.assertIn("Translation", strings["VarFileInfo"])

    def test_a_windows_program_gets_the_icon_and_version_and_keeps_its_manifest(self):
        program, archive, notes = self.assemble("windows", pictures=self.pictures, description="A game")
        self.assertEqual(notes, [])
        data = program.read_bytes()
        pe = struct.unpack_from("<I", data, 0x3C)[0]
        opt = pe + 24
        count = struct.unpack_from("<H", data, pe + 6)[0]
        self.assertEqual(count, 3)  # a section was added
        table = opt + 240
        name, virtual, rva, raw_size, raw = struct.unpack_from("<8sIIII", data, table + 80)
        self.assertEqual(struct.unpack_from("<II", data, opt + 112 + 16), (rva, virtual))
        self.assertEqual(struct.unpack_from("<I", data, opt + 56)[0], -(-(rva + virtual) // 0x1000) * 0x1000)
        resources = icons._Resources()
        resources.read(data[raw:raw + raw_size], rva)
        self.assertEqual(resources.tree[24][1][0x409], b"<assembly/>")  # kept
        self.assertEqual(sorted(resources.tree[3]), [1, 2, 3, 4, 5, 6])
        self.assertNotIn("GODOT_ICON", resources.tree[14])  # the old icon is gone
        self.assertEqual(list(resources.tree[14]), [1])
        group = resources.tree[14][1][0x409]
        self.assertEqual(struct.unpack_from("<HHH", group), (0, 1, 6))
        _, strings = version_strings(resources.tree[16][1][0x409])
        self.assertEqual(strings["StringFileInfo"]["040904B0"]["ProductVersion"], "1.2.3")
        self.assertEqual(strings["StringFileInfo"]["040904B0"]["OriginalFilename"], "My Game.exe")

    def test_a_windows_program_without_a_picture_keeps_its_icon_and_gets_the_version(self):
        program, _, notes = self.assemble("windows", pictures=None)
        data = program.read_bytes()
        pe = struct.unpack_from("<I", data, 0x3C)[0]
        opt = pe + 24
        rva, size = struct.unpack_from("<II", data, opt + 112 + 16)
        name, virtual, vrva, raw_size, raw = struct.unpack_from("<8sIIII", data, opt + 240 + 80)
        resources = icons._Resources()
        resources.read(data[raw:raw + raw_size], vrva)
        self.assertEqual(resources.tree[3][1][0x409], b"old picture")
        self.assertIn(16, resources.tree)

    def test_a_program_with_no_room_for_a_section_is_left_alone_and_said_so(self):
        program = self.temp / "full.exe"
        data = bytearray(tiny_program())
        pe = struct.unpack_from("<I", data, 0x3C)[0]
        struct.pack_into("<I", data, pe + 24 + 240 + 20, pe + 24 + 240 + 90)  # the first section's raw data starts at once
        program.write_bytes(bytes(data))
        with self.assertRaisesRegex(ModotError, "no room"):
            icons.set_resources(program, "g", "1", "", None)
        self.assertEqual(program.read_bytes(), bytes(data))

    def test_not_a_program_is_refused(self):
        notprogram = self.temp / "x.exe"
        notprogram.write_bytes(b"hello")
        with self.assertRaisesRegex(ModotError, "not a Windows program"):
            icons.set_resources(notprogram, "g", "1", "", None)

    def test_the_real_windows_template_takes_them_too(self):
        template = Path.home() / ".local/share/godot/export_templates"
        found = sorted(template.glob("*/windows_release_x86_64.exe"))
        if not found:
            self.skipTest("Godot's Windows export template isn't installed")
        program = self.temp / "real.exe"
        shutil.copy(found[-1], program)
        icons.set_resources(program, "My Game", "1.2.3", "", icons.ico_images(self.pictures))
        data = program.read_bytes()
        pe = struct.unpack_from("<I", data, 0x3C)[0]
        opt = pe + 24
        count = struct.unpack_from("<H", data, pe + 6)[0]
        rva, size = struct.unpack_from("<II", data, opt + 112 + 16)
        sections = [struct.unpack_from("<8sIIII", data, opt + struct.unpack_from("<H", data, pe + 20)[0] + 40 * i) for i in range(count)]
        name, virtual, vrva, raw_size, raw = sections[-1]
        self.assertEqual((vrva, virtual), (rva, size))
        self.assertEqual(sorted(sections, key=lambda s: s[2]), sections)  # in order, and none overlapping
        resources = icons._Resources()
        resources.read(data[raw:raw + raw_size], vrva)
        self.assertEqual(sorted(resources.tree), [3, 14, 16, 24])  # the manifest is still there

    def test_a_mac_app_gets_an_icns_and_names_it(self):
        program, archive, notes = self.assemble("macos", pictures=self.pictures)
        contents = program.parents[1]
        self.assertTrue((contents / "Resources/My Game.icns").read_bytes().startswith(b"icns"))
        with open(contents / "Info.plist", "rb") as plist:
            details = plistlib.load(plist)
        self.assertEqual((details["CFBundleIconFile"], details["CFBundleShortVersionString"]), ("My Game", "1.2.3"))

    def test_a_mac_app_without_a_picture_names_no_icon(self):
        program, _, _ = self.assemble("macos", pictures=None)
        with open(program.parents[1] / "Info.plist", "rb") as plist:
            self.assertNotIn("CFBundleIconFile", plistlib.load(plist))

    def test_a_linux_folder_gets_a_desktop_file_and_the_icon(self):
        program, archive, _ = self.assemble("linux", pictures=self.pictures, description="A game")
        folder = program.parent
        text = (folder / "My Game.desktop").read_text()
        for line in ("Type=Application", "Name=My Game", "Comment=A game", "Icon=My Game", "Terminal=false"):
            self.assertIn(line, text)
        self.assertIn('exec "./My Game"', text)
        self.assertEqual((folder / "My Game.png").read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        with zipfile.ZipFile(archive) as zipped:
            self.assertTrue(any(n.endswith("My Game.desktop") for n in zipped.namelist()))

    def test_a_linux_folder_without_a_picture_names_no_icon(self):
        program, _, _ = self.assemble("linux", pictures=None)
        self.assertNotIn("Icon=", (program.parent / "My Game.desktop").read_text())
        self.assertFalse((program.parent / "My Game.png").exists())

    def test_a_web_page_names_its_favicon(self):
        template = self.temp / "web.zip"
        with zipfile.ZipFile(template, "w") as out:
            out.writestr("godot.js", "//")
            out.writestr("godot.wasm", b"\0asm")
            out.writestr("godot.html", "<head>$GODOT_HEAD_INCLUDE</head>$GODOT_CONFIG$GODOT_URL$GODOT_PROJECT_NAME$GODOT_SPLASH$GODOT_SPLASH_CLASSES$GODOT_THREADS_ENABLED")
        pack = self.temp / "g.pck"
        pack.write_bytes(b"GDPC")
        folder, _ = web.assemble("g", "g", pack, self.temp / "out", template=template, favicon=icons.png(64, self.pictures[64]))
        self.assertIn('<link rel="icon" type="image/png" href="favicon.png">', (folder / "index.html").read_text())
        self.assertEqual((folder / "favicon.png").read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        folder, _ = web.assemble("g", "g", pack, self.temp / "out2", template=template)
        self.assertNotIn("favicon", (folder / "index.html").read_text())

    def test_godot_draws_a_png_and_an_svg_at_every_size(self):
        game = self.temp / "game"
        shutil.copytree(GAME, game)
        (game / "icon.png").write_bytes(icons.png(32, self.pictures[32]))
        (game / "icon.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="64" height="32"><rect width="64" height="32" fill="#ff0000"/></svg>')
        for named in ("icon.png", "icon.svg"):
            source = icons.icon_file(game, "res://" + named)
            self.assertEqual(source, (game / named).resolve())
            drawn = icons.render(game, source)
            self.assertEqual(sorted(drawn), list(icons.SIZES))
            for size, rgba in drawn.items():
                self.assertEqual(len(rgba), size * size * 4)
        wide = drawn[64]  # the 2:1 svg: red in the middle band, clear above and below
        self.assertEqual(wide[(32 * 64 + 32) * 4:(32 * 64 + 32) * 4 + 4], bytes([255, 0, 0, 255]))
        self.assertEqual(wide[3], 0)

    def test_an_icon_outside_the_project_is_not_used(self):
        game = self.temp / "game"
        game.mkdir()
        (self.temp / "outside.png").write_bytes(b"x")
        self.assertIsNone(icons.icon_file(game, "res://../outside.png"))
        self.assertIsNone(icons.icon_file(game, ""))
        self.assertIsNone(icons.icon_file(game, "res://missing.png"))


class WebBuilds(unittest.TestCase):
    """`modot build --web`. The page and the files are checked with a stand-in for Godot's template; the first frame in a
    browser only where a browser and Godot's real web template are here."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.game = self.temp / "game"
        shutil.copytree(GAME, self.game)
        self.template = self.temp / "web_nothreads_release.zip"
        with zipfile.ZipFile(self.template, "w") as out:
            out.writestr("godot.js", "// engine")
            out.writestr("godot.wasm", b"\0asm\1\0\0\0")
            out.writestr("godot.audio.worklet.js", "// worklet")
            out.writestr("godot.html", "<title>$GODOT_PROJECT_NAME</title><script src=\"$GODOT_URL\"></script>"
                                      "<script>const GODOT_CONFIG = $GODOT_CONFIG; const T = $GODOT_THREADS_ENABLED;</script>"
                                      "<img class=\"$GODOT_SPLASH_CLASSES\" src=\"$GODOT_SPLASH\">$GODOT_HEAD_INCLUDE")
        self.pack = self.temp / "game.pck"
        self.pack.write_bytes(b"GDPC" + b"x" * 100)

    def test_assembles_the_page_and_the_files(self):
        folder, archive = web.assemble("My Game", 'My <"Game"> & co', self.pack, self.temp / "out", template=self.template)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), sorted(
            [".modot-build", "index.html", "My Game.js", "My Game.wasm", "My Game.pck", "My Game.audio.worklet.js"]))
        html = (folder / "index.html").read_text()
        self.assertNotIn("$GODOT", html)
        self.assertIn("<title>My Game  co</title>", html)  # nothing in a title can open a tag
        config = json.loads(re.search(r"GODOT_CONFIG = (\{.*?\});", html)[1])
        self.assertEqual(config["executable"], "My Game")
        self.assertEqual(config["fileSizes"], {"My Game.pck": 104, "My Game.wasm": 8})
        self.assertIs(config["ensureCrossOriginIsolationHeaders"], False)
        self.assertIn("T = false", html)
        with zipfile.ZipFile(archive) as zipped:
            self.assertEqual(zipped.namelist()[0], "index.html")  # flat, the page first
            self.assertNotIn(".modot-build", zipped.namelist())
            self.assertEqual(zipped.read("My Game.pck"), self.pack.read_bytes())

    def test_threads_ask_for_the_isolation_headers(self):
        folder, _ = web.assemble("g", "g", self.pack, self.temp / "out", threads=True, template=self.template)
        html = (folder / "index.html").read_text()
        self.assertIn("T = true", html)
        self.assertTrue(json.loads(re.search(r"GODOT_CONFIG = (\{.*?\});", html)[1])["ensureCrossOriginIsolationHeaders"])

    def test_a_template_that_is_not_one_is_refused(self):
        bad = self.temp / "bad.zip"
        with zipfile.ZipFile(bad, "w") as out:
            out.writestr("readme.txt", "no")
        with self.assertRaisesRegex(ModotError, "not a Godot web template"):
            web.assemble("g", "g", self.pack, self.temp / "out", template=bad)

    def test_a_missing_template_says_where_to_put_it(self):
        with mock.patch.dict(os.environ, {"MODOT_WEB_TEMPLATE": ""}), \
                mock.patch.object(web, "engine_folder", return_value=None), \
                mock.patch.object(web, "find_importer", side_effect=ModotError("no Godot")):
            with self.assertRaises(ModotError) as caught:
                web.find_template()
        self.assertIn("web_nothreads_release.zip", str(caught.exception))
        self.assertIn("--web-template", str(caught.exception))
        with self.assertRaisesRegex(ModotError, "is not a file"):
            web.find_template(given=self.temp / "nope.zip")

    def test_the_pack_does_not_replace_a_folder_modot_did_not_make(self):
        (self.temp / "out/g-web").mkdir(parents=True)
        with self.assertRaisesRegex(ModotError, "didn't make it"):
            web.assemble("g", "g", self.pack, self.temp / "out", template=self.template)

    def test_serve_sets_the_headers_and_the_wasm_type(self):
        import threading
        import urllib.request
        folder, _ = web.assemble("g", "g", self.pack, self.temp / "out", template=self.template)
        httpd = web.server(folder)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        base = f"http://127.0.0.1:{httpd.server_address[1]}/"
        for name, kind in (("", "text/html"), ("g.wasm", "application/wasm"), ("g.js", "text/javascript")):
            with urllib.request.urlopen(base + name) as reply:
                self.assertTrue(reply.headers["Content-Type"].startswith(kind), (name, reply.headers["Content-Type"]))
                self.assertEqual(reply.headers["Cross-Origin-Opener-Policy"], "same-origin")
                self.assertEqual(reply.headers["Cross-Origin-Embedder-Policy"], "require-corp")
                self.assertEqual(reply.headers["Cache-Control"], "no-store")
        with self.assertRaises(ModotError):
            web.server(self.temp)  # no index.html there

    def test_colours_are_counted_in_a_png(self):
        def png(rows, kind):
            def chunk(tag, body):
                return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body))
            width, step = len(rows[0]), 3 if kind == 2 else 4
            raw = b"".join(bytes([0]) + bytes(sum(([a & 255 for a in px] for px in row), [])) for row in rows)
            return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, len(rows), 8, kind, 0, 0, 0)) \
                + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
        flat = self.temp / "flat.png"
        flat.write_bytes(png([[(0, 0, 0)] * 4] * 3, 2))
        self.assertEqual(web.colours(flat), 1)
        self.assertEqual(web.colours(self.temp / "game/project.godot"), 0)  # not a PNG

    def test_the_words_are_checked(self):
        def modot(*words):
            done = subprocess.run([sys.executable, "-m", "modot", *words], capture_output=True, text=True, encoding="utf-8",
                                  cwd=GAME.parent.parent)
            return done.returncode, json.loads(done.stdout)
        code, answer = modot("build", "--threads", "-p", str(self.game))
        self.assertEqual(code, 1)
        self.assertIn("add --web", answer["error"])
        code, answer = modot("serve", str(self.temp))
        self.assertEqual(code, 1)
        self.assertIn("index.html", answer["error"])

    def test_a_build_with_web_alone_makes_only_the_web_build(self):
        with mock.patch.object(web, "check", return_value={"starts": True}) as looked, \
                mock.patch.object(package, "make_pack", side_effect=lambda project, pack, opengl: (pack.write_bytes(b"GDPC"), "forward_plus")[1]) as packed:
            result = package.build(self.game, ["web"], self.temp / "out", web={"template": self.template})
        self.assertEqual(list(result["built"]), ["web"])
        self.assertEqual(packed.call_args.args[2], True)  # the web has OpenGL only
        entry = result["built"]["web"]
        self.assertTrue(Path(entry["page"]).is_file() and Path(entry["zip"]).is_file())
        self.assertEqual(entry["serve"], f"modot serve {entry['folder']}")
        self.assertTrue(looked.called)
        self.assertEqual(result["renderer"], "gl_compatibility")

    def test_the_first_frame_is_seen_in_a_browser(self):
        """The real thing: Godot's own template and a browser, where both are here."""
        from modot.platform import find_browser
        if not find_browser():
            self.skipTest("no Chromium-based browser here (set MODOT_BROWSER)")
        try:
            real = web.find_template()
        except ModotError:
            self.skipTest("Godot's web export template isn't installed for this Godot (or set MODOT_WEB_TEMPLATE)")
        listening, started = [], []
        real_launch, real_colours = web.launch, web.colours

        def launch(*words):
            process, connect = real_launch(*words)
            started.append(process.pid)
            return process, connect

        def colours(png):  # the browser is still running here
            listening.extend(self.browser_listening(started[0]))
            return real_colours(png)
        with mock.patch.object(web, "launch", launch), mock.patch.object(web, "colours", colours):
            result = package.build(self.game, ["web"], self.temp / "out", web={"template": real})
        entry = result["built"]["web"]
        self.assertIs(entry["starts"], True, entry)
        self.assertGreater(entry["colours"], 1)
        self.assertIn("Godot Engine", entry["console"][0])
        self.assertEqual(listening, [], "the browser listened on a port, which another program could use to drive it")

    @staticmethod
    def browser_listening(pid):
        """Listening TCP sockets held by the browser and its children (Linux only; nothing elsewhere)."""
        proc = Path("/proc")
        if not (proc / "net/tcp").is_file():
            return []
        inodes = set()
        for table in ("net/tcp", "net/tcp6"):
            if (proc / table).is_file():
                for line in (proc / table).read_text().splitlines()[1:]:
                    fields = line.split()
                    if fields[3] == "0A":
                        inodes.add(fields[9])
        tree, parents = {pid}, {}
        for entry in proc.iterdir():
            if entry.name.isdigit():
                try:
                    parents[int(entry.name)] = int((entry / "stat").read_text().rsplit(")", 1)[1].split()[1])
                except (OSError, ValueError, IndexError):
                    pass
        grew = True
        while grew:
            grew = False
            for child, parent in parents.items():
                if parent in tree and child not in tree:
                    tree.add(child)
                    grew = True
        held = []
        for member in tree:
            try:
                for fd in (proc / str(member) / "fd").iterdir():
                    target = os.readlink(fd)
                    if target.startswith("socket:[") and target[8:-1] in inodes:
                        held.append(target)
            except OSError:
                pass
        return held

    def test_a_browser_in_the_project_is_not_used(self):
        """A game can't bring its own browser: not on PATH inside the project, not in the current folder."""
        from modot.platform import find_browser
        fake = self.game / "bin"
        fake.mkdir()
        name = "chromium.bat" if sys.platform == "win32" else "chromium"
        (fake / name).write_text("#!/bin/sh\nexit 0\n")
        (fake / name).chmod(0o755)
        empty = self.temp / "home"
        empty.mkdir()
        with mock.patch.dict(os.environ, {"PATH": str(fake) + os.pathsep + str(self.temp / "nothing"), "MODOT_BROWSER": "",
                                          "PLAYWRIGHT_BROWSERS_PATH": str(empty), "PROGRAMFILES": "", "PROGRAMFILES(X86)": "",
                                          "LOCALAPPDATA": ""}), \
                mock.patch("pathlib.Path.home", return_value=empty), mock.patch("modot.platform.MAC", False):
            self.assertIsNone(find_browser(self.game))
            self.assertTrue(web.check(self.temp, project=self.game)["starts"].startswith("not tried"))

    def test_the_browser_variable_must_be_a_full_path(self):
        from modot.platform import find_browser
        with mock.patch.dict(os.environ, {"MODOT_BROWSER": "chromium"}):
            with self.assertRaisesRegex(ModotError, "full path"):
                find_browser()
        with mock.patch.dict(os.environ, {"MODOT_BROWSER": str(self.temp / "nope")}):
            with self.assertRaisesRegex(ModotError, "not a program"):
                find_browser()


if __name__ == "__main__":
    unittest.main()
