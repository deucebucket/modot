"""Runs against real Godot and the tiny game in tests/game."""

import os
import shutil
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

from modot import trial
from modot.cli import differences, film, parse_moves
from modot.platform import ModotError, drawing_mode
from modot.session import Session, check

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

    def test_nonsense_is_refused(self):
        for text in ("hold right", "fly to the moon", "hold right soon"):
            with self.assertRaises(ModotError):
                parse_moves(text)

    def test_differences(self):
        self.assertEqual(differences({"a": 1, "b": [1]}, {"a": 1, "b": [2, 3]}),
                         {"b[0]": [1, 2], "b[1]": [None, 3]})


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

    def test_menus_react_to_moves(self):
        self.session.start()
        events, ticks = parse_moves("tap ui_accept, wait 100ms, tap ui_accept, wait 100ms")
        self.session.ask({"cmd": "play", "events": events, "ticks": ticks})
        self.assertEqual(self.session.ask({"cmd": "feel", "node": "Main"})["pressed"], 2)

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
        self.assertEqual(report["bots"]["bot"]["still_playing"], [2, 2, 2, 2, 2])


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

    def test_without_drawing_it_says_what_to_do(self):
        self.session.start()
        with self.assertRaisesRegex(ModotError, "--draw window"):
            self.look()


if __name__ == "__main__":
    unittest.main()
