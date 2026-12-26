"""`modot edit`, `modot project` and `modot new`: making a game's files with Godot's own code."""

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from .platform import ModotError, find_importer, game_environment
from .session import read_errors

HAND = Path(__file__).with_name("hand.gd")
WORD = r'(?:"[^"]+"|\S+)'  # names with spaces go in quotes

EDITS = [  # (pattern, example)
    (rf"(?P<do>new) (?P<type>\w+)(?: (?P<name>{WORD}))?", "new Node2D Player"),
    (rf"(?P<do>add) (?P<type>res://\S+|\w+)(?: (?!in )(?P<name>{WORD}))?(?: in (?P<in>{WORD}))?", "add Sprite2D Body in Arm"),
    (rf"(?P<do>remove) (?P<node>{WORD})", "remove Arm/Body"),
    (rf"(?P<do>rename) (?P<node>{WORD}) (?P<name>{WORD})", "rename Body Torso"),
    (rf"(?P<do>move) (?P<node>{WORD})(?: in (?P<in>{WORD}))?(?: at (?P<at>-?\d+))?", "move Body in Arm at 0"),
    (rf"(?P<do>copy) (?P<node>{WORD}) (?P<name>{WORD})", "copy Body Body2"),
    (r"(?P<do>set) (?P<target>[^=]*?\.[^=]+?)\s*=\s*(?P<value>.+)", "set Body.position = Vector2(10, 20)"),
    (r"(?P<do>call) (?P<target>[^(]*\.\w+)\((?P<args>.*)\)", 'call Map.set_cell(Vector2i(0, 0), 0, Vector2i(1, 0))'),
    (rf"(?P<do>connect) (?P<node>[^.]*)\.(?P<signal>\w+) (?:-> )?(?P<to>[^.]*)\.(?P<method>\w+)", "connect Timer.timeout -> ._on_timer"),
    (rf"(?P<do>disconnect) (?P<node>[^.]*)\.(?P<signal>\w+) (?:-> )?(?P<to>[^.]*)\.(?P<method>\w+)", "disconnect Timer.timeout -> ._on_timer"),
    (rf"(?P<do>group) (?P<node>{WORD}) (?P<group>\w+)", "group Body enemies"),
    (rf"(?P<do>ungroup) (?P<node>{WORD}) (?P<group>\w+)", "ungroup Body enemies"),
    (rf"(?P<do>unique) (?P<node>{WORD})", "unique Body"),
    (r"(?P<do>frames) (?P<name>\w+) from (?P<file>res://.+?) (?P<columns>\d+)x(?P<rows>\d+)(?: only (?P<first>\d+)-(?P<last>\d+))?"
     r"(?: at (?P<fps>[\d.]+))?(?: (?P<once>once))?", "frames run from res://art/run.png 8x1 at 12"),
    (r"(?P<do>tiles) (?P<file>res://.+?) (?P<width>\d+)x(?P<height>\d+)(?: (?P<solid>solid))?", "tiles res://art/walls.png 16x16 solid"),
    (rf"(?P<do>paint) (?P<node>{WORD}) (?P<x>-?\d+),(?P<y>-?\d+)(?: to (?P<x2>-?\d+),(?P<y2>-?\d+))?"
     r" with (?:nothing|(?P<tx>\d+),(?P<ty>\d+)(?: source (?P<source>\d+))?)", "paint Map 0,10 to 40,10 with 1,0"),
    (rf"(?P<do>editable) (?P<node>{WORD})", "editable Foe"),
    (rf"(?P<do>layout) (?P<node>{WORD}) (?P<layout>[A-Za-z][\w -]*)", "layout Menu full rect"),
]
# The editor's anchor menu, in the order of Godot's Control.LayoutPreset: "full rect" is 15.
LAYOUTS = ["top left", "top right", "bottom left", "bottom right", "center left", "center top", "center right",
           "center bottom", "center", "left wide", "top wide", "right wide", "bottom wide", "vcenter wide", "hcenter wide",
           "full rect"]
SETTINGS = [
    (r"(?P<do>set) (?P<name>[\w./-]+)\s*=\s*(?P<value>.+)", "set display/window/size/viewport_width = 640"),
    (r"(?P<do>get) (?P<name>[\w./-]+)", "get display/window/size/viewport_width"),
    (r"(?P<do>reset) (?P<name>[\w./-]+)", "reset display/window/size/viewport_width"),
    (r"(?P<do>action) (?P<name>\w+)(?P<inputs>(?: \w+:\S+)*)(?: deadzone (?P<deadzone>\d*\.?\d+))?", "action jump key:Space pad:a"),
    (r"(?P<do>unaction) (?P<name>\w+)", "unaction jump"),
    (rf"(?P<do>bus) (?P<name>{WORD})(?: (?P<volume>-?[\d.]+))?(?: to (?P<to>{WORD}))?", "bus Music -6 to Master"),
    (rf"(?P<do>unbus) (?P<name>{WORD})", "unbus Music"),
    (r"(?P<do>autoload) (?P<name>\w+) (?P<path>res://\S+)", "autoload Score res://score.gd"),
    (r"un(?P<do>autoload) (?P<name>\w+)(?P<path>)", "unautoload Score"),
]


def read_step(text, language):
    text = text.strip()
    for pattern, _ in language:
        match = re.fullmatch(pattern, text, re.S)
        if match:
            step = {k: v[1:-1] if v and k not in ("value", "args") and v[0] == v[-1] == '"' and len(v) > 1 else v
                    for k, v in match.groupdict().items()}
            step["text"] = text
            for key in ("name", "in"):
                if key in step and step[key] is None and step["do"] in ("new", "add"):
                    step[key] = ""
            if step["do"] == "action":
                step["inputs"] = step["inputs"].split()
                step["deadzone"] = float(step["deadzone"] or 0.2)
            return step
    word = text.split(" ")[0]
    examples = [e for _, e in language if e.split(" ")[0] == word] or [e for _, e in language]
    raise ModotError(f"Can't read the step '{text}'.", examples=examples)


def ask_godot(project, request):
    """Runs hand.gd once. It needs the Godot with editor code in it, which knows how scenes nest."""
    with tempfile.TemporaryDirectory(prefix="modot-make-") as folder:
        asked, answer, log = (Path(folder) / name for name in ("request.json", "answer.json", "log"))
        asked.write_text(json.dumps(request), encoding="utf-8")
        with open(log, "w") as out:
            try:
                subprocess.run([find_importer(), "--headless", "--path", str(project), "--script", str(HAND), "--",
                                f"--modot-request={asked.as_posix()}", f"--modot-answer={answer.as_posix()}"],
                               stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, timeout=120,
                               env=game_environment())
            except subprocess.TimeoutExpired:
                raise ModotError("Godot took over 2 minutes and was stopped.", errors=read_errors(log)) from None
        errors = read_errors(log)
        if not answer.is_file() or not answer.stat().st_size:
            raise ModotError("Godot stopped before finishing. Nothing was saved.", errors=errors)
        result = json.loads(answer.read_text(encoding="utf-8"))
    if errors:
        result["errors"] = errors
    if "error" in result:
        raise ModotError(result.pop("error"), **result)
    return result


def resource_path(project, name):
    """Accepts res://a/b.tscn, a/b.tscn, or a real path inside the project."""
    if name.startswith("res://"):
        name = name[6:]
    if ".." in re.split(r"[/\\]", name):
        raise ModotError(f"{name} goes up a folder with '..'. Name it from the top of the project, such as res://art/hero.png.")
    # Not resolved first: that follows links, and on Windows it also corrects the spelling, which the finished game won't.
    path, root = Path(os.path.normpath(project / name)), Path(os.path.normpath(project))
    if not path.is_relative_to(root):  # a real path, when the project was named through a link
        path, root = (project / name).resolve(), project.resolve()
    if not path.is_relative_to(root) or not path.resolve().is_relative_to(root.resolve()):
        raise ModotError(f"{name} is outside the project.")  # also through a link inside it that points out
    return "res://" + path.relative_to(root).as_posix()


def edit(project, file, steps, replace):
    path = resource_path(project, file)
    if Path(path).suffix not in (".tscn", ".scn", ".tres", ".res"):
        raise ModotError(f"{path} is not a scene (.tscn) or a resource (.tres). Edit other files as text.")
    parsed = [read_step(s, EDITS) for s in steps]
    for step in parsed:
        if step["do"] == "layout":
            step["preset"] = layout_preset(step["layout"])
    if any(s["do"] == "new" for s in parsed[1:]):
        raise ModotError("'new' starts a file, so it must be the first step. To put a node in a scene, use 'add'.")
    return ask_godot(project, {"job": "edit", "file": path, "steps": parsed, "replace": replace})


def layout_preset(name):
    """The number of a layout from the editor's anchor menu, named as there: "full rect", "Center", "top_wide"."""
    words = " ".join(re.sub(r"[_-]", " ", name).lower().replace("centre", "center").split())
    words = {"full": "full rect", "v center wide": "vcenter wide", "h center wide": "hcenter wide"}.get(words, words)
    if words not in LAYOUTS:
        raise ModotError(f"There is no layout '{name}'.", layouts=LAYOUTS)
    return LAYOUTS.index(words)


def settings(project, steps):
    return ask_godot(project, {"job": "project", "steps": [read_step(s, SETTINGS) for s in steps]})


MAIN = '''extends Node2D
## Runs the game. modot reads modot_state() to know what is going on.


func _ready() -> void:
	add_to_group("modot")


func modot_state() -> Dictionary:
	return {"player_x": $Player.position.x, "player_y": $Player.position.y}
'''
PLAYER = '''extends CharacterBody2D

@export var speed := 200.0


func _physics_process(_delta: float) -> void:
	velocity = Input.get_vector("move_left", "move_right", "move_up", "move_down") * speed
	move_and_slide()
'''
BOT = '''extends RefCounted
## Plays by itself for `modot play --bot`. Returns the actions to hold this tick.


func act(game: Node) -> Dictionary:
	return {"move_right": game.modot_state()["player_x"] < 600.0}
'''


def new(folder, name):
    folder = Path(folder).resolve()
    if folder.exists() and any(folder.iterdir()):
        raise ModotError(f"{folder} is not empty.")
    folder.mkdir(parents=True, exist_ok=True)
    try:
        _fill(folder, name)
    except ModotError:
        shutil.rmtree(folder)  # it was empty or new, so everything in it is ours
        raise
    return {"made": str(folder), "next": [f"cd {folder}", "modot start", 'modot play "hold right 1s"']}


def _fill(folder, name):
    (folder / "modot").mkdir()
    (folder / "project.godot").write_text("config_version=5\n", encoding="utf-8")
    (folder / ".gitignore").write_text(".godot/\nbuilds/\n", encoding="utf-8")
    (folder / "main.gd").write_text(MAIN, encoding="utf-8")
    (folder / "player.gd").write_text(PLAYER, encoding="utf-8")
    (folder / "modot/bot.gd").write_text(BOT, encoding="utf-8")
    settings(folder, [
        f"set application/config/name = {json.dumps(name or folder.name)}",
        'set application/config/features = PackedStringArray("4.8", "GL Compatibility")',
        "set rendering/renderer/rendering_method = gl_compatibility",
        *(f"action move_{way} key:{key} key:{way.capitalize()} pad:{way} stick:{stick}" for way, key, stick in
          (("left", "A", "left_x-"), ("right", "D", "left_x+"), ("up", "W", "left_y-"), ("down", "S", "left_y+")))])
    edit(folder, "main.tscn", [
        "new Node2D Main", "set .script = res://main.gd", "add CharacterBody2D Player", "set Player.script = res://player.gd",
        "set Player.position = Vector2(300, 300)", "add CollisionShape2D Shape in Player",
        "set Player/Shape.shape = new RectangleShape2D", "set Player/Shape.shape.size = Vector2(40, 40)",
        "add ColorRect Body in Player", "set Player/Body.offset_left = -20", "set Player/Body.offset_top = -20",
        "set Player/Body.offset_right = 20", "set Player/Body.offset_bottom = 20", "set Player/Body.color = #33ccff"], False)
    settings(folder, ["set application/run/main_scene = res://main.tscn"])
