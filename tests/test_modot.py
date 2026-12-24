"""Runs against real Godot and the tiny game in tests/game."""

import getpass
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path
from unittest import mock

from modot import package, trial
from modot.cli import differences, film, parse_moves, shorten
from modot.platform import ModotError, drawing_mode, find_godot, start_display
from modot.ready import import_new, refuse_broken
from modot.platform import find_xvfb
from modot.session import Session, check, dotnet_missing, project_renderer, read_errors
from modot.tests_of_game import run_tests

# How to draw in tests: hidden, window, or off to skip them where there is no screen.
DRAW = os.environ.get("MODOT_TEST_DRAW") or drawing_mode(None)
GAME = Path(__file__).with_name("game")


class Moves(unittest.TestCase):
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


class Playing(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.game = Path(temp.name) / "game"
        shutil.copytree(GAME, self.game)
        self.session = Session(self.game, Path(temp.name) / "session")
        self.addCleanup(self.session.stop)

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
        for wrong in ("0" * 32, "", None):
            self.assertEqual(self.session._send({**info, "token": wrong}, {"cmd": "do", "name": "leave"}, timeout=10), "")
        self.assertEqual(self.session.ask({"cmd": "feel"})["x"], 0)  # nothing was done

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

    def test_new_art_is_imported_once(self):
        picture = self.game / "dot.png"
        def draw(color):
            row = b"\0" + bytes(color) * 4
            chunk = lambda kind, body: struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
            picture.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0))
                                + chunk(b"IDAT", zlib.compress(row * 4)) + chunk(b"IEND", b""))
        draw((255, 0, 0))
        self.assertEqual(import_new(self.game), ["dot.png"])
        self.assertEqual(import_new(self.game), [])
        draw((0, 255, 0))
        self.assertEqual(import_new(self.game), ["dot.png"])
        os.utime(picture)  # touched, but the same picture
        self.assertEqual(import_new(self.game), [])

    def test_a_broken_game_is_not_started(self):
        folder = self.game.parent / "session"
        refuse_broken(self.game, folder)
        (self.game / "bad.gd").write_text('extends Node\nvar x: int = "no"\n')
        with self.assertRaises(ModotError) as caught:
            refuse_broken(self.game, folder)
        self.assertEqual(caught.exception.extra["broken"], ["res://bad.gd"])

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
        self.assertIn("started", modot("start", "--anyway"))

    def test_two_sessions_at_once(self):
        one, two = (Session.for_project(self.game, name) for name in ("one", "two"))
        for session in (one, two):
            self.addCleanup(session.stop)
            session.start()
        one.ask({"cmd": "play", "ticks": 60})
        self.assertEqual([s.ask({"cmd": "feel"})["steps"] for s in (one, two)], [60, 0])
        with self.assertRaises(ModotError):
            Session.for_project(self.game, "../up")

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


class Building(unittest.TestCase):
    """Uses the installed Godot as the program that runs the finished game, so nothing is downloaded."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.game = self.temp / "game"
        shutil.copytree(GAME, self.game)
        given = os.environ.get("MODOT_TEST_TEMPLATE")  # a real one, once it has been built
        template = Path(given) if given else self.temp / "template.zip"
        if not given:
            with zipfile.ZipFile(template, "w") as out:
                program = find_godot().replace("_console", "")
                out.write(program, "game.exe" if sys.platform == "win32" else "game")
        self.addCleanup(setattr, package, "PACKING", package.PACKING)
        package.PACKING = zipfile.ZIP_STORED  # the full Godot takes long to compress
        self.real_template = package.template
        self.addCleanup(setattr, package, "template", package.template)
        package.template = lambda system: template

    def test_builds_a_game_that_starts_by_itself(self):
        result = package.build(self.game, [package.this_system()], self.temp / "out")
        built = result["built"][package.this_system()]
        self.assertIs(built["starts"], True, built)
        with zipfile.ZipFile(built["zip"]) as archive:
            self.assertTrue(any(name.endswith(".pck") for name in archive.namelist()))
        self.assertFalse((self.game / "export_presets.cfg").exists())
        shutil.rmtree(self.game)  # the finished game must not need the project
        self.assertEqual(package.try_out(Path(built["program"])), (0, []))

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
        package.RELEASE, package.data_folder = self.temp.as_uri(), lambda: self.temp / "data"
        with self.assertRaises(ModotError), mock.patch.object(package, "engine_folder", lambda: None):
            self.real_template("linux")
        self.assertEqual([p for p in (self.temp / "data").rglob("*") if p.is_file()], [])

    def test_3d_games_are_refused_clearly(self):
        (self.game / "sky.tscn").write_text('[gd_scene format=3]\n\n[node name="Glow" type="WorldEnvironment"]\n')
        with self.assertRaises(ModotError) as caught:
            package.build(self.game, [package.this_system()], self.temp / "out")
        self.assertEqual(caught.exception.extra, {"uses": ["WorldEnvironment"], "files": ["sky.tscn"]})
        with mock.patch.dict(os.environ, MODOT_ENGINE=str(self.temp), MODOT_GODOT=""):
            with self.assertRaises(ModotError) as caught:
                import_new(self.game)
        self.assertIn("standalone modot leaves out", str(caught.exception))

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

    def test_without_drawing_it_says_what_to_do(self):
        self.session.start()
        with self.assertRaisesRegex(ModotError, "--draw window"):
            self.look()


class Renderers(unittest.TestCase):
    """The same 3D scene drawn hidden and in a window on the same graphics card must look the same."""

    def setUp(self):
        if os.environ.get("MODOT_ENGINE"):
            self.skipTest("the trimmed Godot has no 3D")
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


if __name__ == "__main__":
    unittest.main()
