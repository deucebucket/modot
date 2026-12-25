"""Measures the trimmed Godot against the official one: the same seeded play on both.

    python engine/measure.py --full Godot_v4.8-stable_linux.x86_64 --trimmed path/to/standalone/engine

Each engine plays each made-up game (2D and 3D boxes that fall and pile up, many of them) a few times. The
answer is one JSON object with, for each game and engine: time per tick (median over the runs), time from start
until the game answers, peak memory of the game (Linux only), the size of the program, and whether the end
state and the picture are the same as the official Godot's. Give --project to measure a game of your own, with
--moves for what to play.
"""

import argparse
import hashlib
import json
import os
import statistics
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from modot.session import Session, find_project  # noqa: E402  (this checkout's modot, not an installed one)

BOXES = """extends Node{dim}

## Many boxes fall onto a floor and pile up: physics, scripts and drawing all have work every tick.
const COUNT := {count}

func _ready() -> void:
	var floor_body := StaticBody{dim}.new()
	var floor_shape := CollisionShape{dim}.new()
	floor_shape.shape = {floor_shape}
	floor_body.add_child(floor_shape)
	floor_body.position = {floor_at}
	add_child(floor_body)
	for i in COUNT:
		var body := RigidBody{dim}.new()
		body.name = "Box%d" % i
		var shape := CollisionShape{dim}.new()
		shape.shape = {box_shape}
		body.add_child(shape)
		var look := {look}
		body.add_child(look)
		body.position = {box_at}
		add_child(body)
	{camera}

func _physics_process(_delta: float) -> void:
	var total := 0.0
	for i in 2000:
		total += sin(i * 0.001) * cos(i * 0.002)
	set_meta("work", total)
"""

GAMES = {
    "boxes2d": dict(
        dim="2D", count=600,
        floor_shape="WorldBoundaryShape2D.new()", floor_at="Vector2(0, 700)",
        box_shape="RectangleShape2D.new(); shape.shape.size = Vector2(24, 24)",
        look="ColorRect.new(); look.size = Vector2(24, 24); look.position = Vector2(-12, -12)",
        box_at="Vector2(100 + (i % 40) * 26, 600 - (i / 40) * 26 - fposmod(sin(i * 12.9898) * 437.58, 1.0) * 4)",
        camera=""),
    "boxes3d": dict(
        dim="3D", count=400,
        floor_shape="WorldBoundaryShape3D.new()", floor_at="Vector3.ZERO",
        box_shape="BoxShape3D.new()",
        look="MeshInstance3D.new(); look.mesh = BoxMesh.new()",
        box_at="Vector3((i % 10) * 1.1 - 5, 1 + (i / 100) * 1.1 + fposmod(sin(i * 12.9898) * 437.58, 1.0) * 0.05, ((i / 10) % 10) * 1.1 - 5)",
        camera=("var camera := Camera3D.new(); camera.position = Vector3(0, 8, 16); add_child(camera); "
                "camera.look_at(Vector3.ZERO); var sun := DirectionalLight3D.new(); sun.rotation = Vector3(-1, 0.6, 0); "
                "add_child(sun)")),
}


def make_game(folder, name):
    """A made-up game: one scene whose script builds the boxes."""
    folder.mkdir(parents=True)
    (folder / "project.godot").write_text(
        f'config_version=5\n\n[application]\n\nconfig/name="{name}"\nrun/main_scene="res://main.tscn"\n\n'
        '[physics]\n\ncommon/physics_ticks_per_second=60\n\n[rendering]\n\n'
        'renderer/rendering_method="gl_compatibility"\n', encoding="utf-8")
    settings = GAMES[name]
    (folder / "main.gd").write_text(BOXES.format(**settings), encoding="utf-8")
    (folder / "main.tscn").write_text(
        f'[gd_scene load_steps=2 format=3]\n\n[ext_resource type="Script" path="res://main.gd" id="1"]\n\n'
        f'[node name="Main" type="Node{settings["dim"]}"]\nscript = ExtResource("1")\n', encoding="utf-8")
    return folder


def modot(project, environment, *words, timeout=900):
    done = subprocess.run([sys.executable, "-m", "modot", "-p", str(project), "--session", "measure", *words],
                          env=environment, cwd=HERE.parent, capture_output=True, text=True, timeout=timeout)
    try:
        answer = json.loads(done.stdout)
    except json.JSONDecodeError:
        raise SystemExit(f"modot {' '.join(words)} gave no answer: {(done.stdout + done.stderr)[-600:]}")
    if "error" in answer:
        raise SystemExit(f"modot {' '.join(words)}: {answer}")
    return answer


def peak_memory_mb(pid):
    """The most memory the game held (VmHWM), where the system tells it (Linux)."""
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmHWM:"):
                return round(int(line.split()[1]) / 1024, 1)
    except OSError:
        pass
    return None


def pixels(path):
    """The pixels of a PNG that Godot wrote (RGB or RGBA, 8 bits), unfiltered."""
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
    raw, stride, out, above = zlib.decompress(packed), width * size, bytearray(), bytes(width * size)
    for y in range(height):
        start = y * (stride + 1)
        rule, row = raw[start], bytearray(raw[start + 1:start + 1 + stride])
        for x in range(stride):
            left, up = row[x - size] if x >= size else 0, above[x]
            corner = above[x - size] if x >= size else 0
            guess = left + up - corner
            near = min((left, up, corner), key=lambda v: abs(guess - v))
            row[x] = (row[x] + (0, left, up, (left + up) // 2, near)[rule]) & 255
        out += row
        above = row
    return width, height, size, bytes(out)


def picture_difference(a, b):
    """Share of pixels that differ by more than a little, 0 to 1; None when the sizes differ."""
    wa, ha, sa, pa = pixels(a)
    wb, hb, sb, pb = pixels(b)
    if (wa, ha) != (wb, hb):
        return None
    differ = 0
    for i in range(wa * ha):
        x, y = pa[i * sa:i * sa + 3], pb[i * sb:i * sb + 3]
        if max(abs(x[c] - y[c]) for c in range(3)) > 8:
            differ += 1
    return round(differ / (wa * ha), 4)


def run_once(project, environment, args, pictures, label):
    began = time.perf_counter()
    modot(project, environment, "start", "--seed", str(args.seed), "--draw", args.draw,
                    "--max-time", "900")
    start_s = time.perf_counter() - began
    try:
        pid = (Session.for_project(find_project(project), "measure").info() or {}).get("pid")
        played = modot(project, environment, "play", args.moves)
        memory = peak_memory_mb(pid) if pid else None
        state = modot(project, environment, "feel", args.feel or "")
        picture = None
        if args.draw != "off":
            picture = modot(project, environment, "look", "--out", str(pictures / f"{label}.png"))["image"]
    finally:
        modot(project, environment, "stop")
    return {"start_s": start_s, "tick_ms": played["tick_ms"]["avg"], "tick_p95_ms": played["tick_ms"]["p95"],
            "memory_mb": memory, "state": hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()[:16],
            "picture": picture}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--full", required=True, help="the official Godot, the same version as the trimmed one")
    parser.add_argument("--trimmed", required=True, help="the engine folder of standalone modot")
    parser.add_argument("--project", help="a game of your own (default: the made-up box games)")
    parser.add_argument("--moves", default="wait 10s", help="what to play (default: wait 10s)")
    parser.add_argument("--feel", help="the node whose state is compared (default: Box399 of the made-up "
                        "games, high in the pile; the whole scene for --project)")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--draw", default="hidden", choices=["hidden", "off"],
                        help="hidden: also compare a picture (needs drawing); off: no pictures")
    args = parser.parse_args()
    if args.feel is None and not args.project:
        args.feel = "Box%d" % (min(game["count"] for game in GAMES.values()) - 1)

    base = {k: v for k, v in os.environ.items() if k not in ("MODOT_GODOT", "MODOT_ENGINE")}
    base["PYTHONPATH"] = str(HERE.parent)
    engines = {"full": dict(base, MODOT_GODOT=str(Path(args.full).resolve())),
               "trimmed": dict(base, MODOT_ENGINE=str(Path(args.trimmed).resolve()))}
    report = {"seed": args.seed, "runs": args.runs, "moves": args.moves, "games": {}}
    if hasattr(os, "getloadavg"):
        report["load_before"] = round(os.getloadavg()[0], 1)  # times mean little on a busy computer
    with tempfile.TemporaryDirectory(prefix="modot-measure-") as temp:
        temp = Path(temp)
        games = {Path(args.project).name: Path(args.project).resolve()} if args.project else \
            {name: make_game(temp / name, name) for name in GAMES}
        pictures = temp / "pictures"
        pictures.mkdir()
        for name, project in games.items():
            found, all_runs = {}, {engine: [] for engine in engines}
            for i in range(args.runs):  # in turns, so that a busy moment of the computer falls on both
                for engine, environment in engines.items():
                    all_runs[engine].append(run_once(project, environment, args, pictures, f"{name}-{engine}-{i}"))
            for engine, environment in engines.items():
                runs = all_runs[engine]
                program = subprocess.run([sys.executable, "-c", "from modot.platform import find_godot; import sys; "
                                          "print(find_godot(__import__('pathlib').Path(sys.argv[1])))", str(project)],
                                         env=environment, capture_output=True, text=True).stdout.strip()
                found[engine] = {
                    "program": Path(program).name,
                    "program_mb": round(Path(program).stat().st_size / 1e6, 1) if program else None,
                    "tick_ms": statistics.median(r["tick_ms"] for r in runs),
                    "tick_p95_ms": statistics.median(r["tick_p95_ms"] for r in runs),
                    "start_s": round(statistics.median(r["start_s"] for r in runs), 2),
                    "memory_mb": statistics.median(r["memory_mb"] for r in runs) if runs[0]["memory_mb"] else None,
                    "same_state_every_run": len({r["state"] for r in runs}) == 1,
                    "_state": runs[0]["state"], "_picture": runs[0]["picture"],
                }
            full, trimmed = found["full"], found["trimmed"]
            trimmed["same_state_as_full"] = trimmed.pop("_state") == full.pop("_state")
            a, b = full.pop("_picture"), trimmed.pop("_picture")
            if a and b:
                trimmed["picture_differs"] = picture_difference(a, b)
            trimmed["slower_per_tick"] = f"{(trimmed['tick_ms'] / full['tick_ms'] - 1) * 100:+.0f}%"
            report["games"][name] = found
    if hasattr(os, "getloadavg"):
        report["load_after"] = round(os.getloadavg()[0], 1)
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
