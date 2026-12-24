"""Runs against real Godot and the tiny game in tests/game."""

import shutil
import tempfile
import unittest
from pathlib import Path

from modot import trial
from modot.cli import differences, parse_moves
from modot.session import ModotError, Session, check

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


if __name__ == "__main__":
    unittest.main()
