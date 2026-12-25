"""Uses standalone modot the way someone who just unpacked it would, with nothing else installed."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

folder = Path(sys.argv[1]).resolve()
program = folder / ("modot.exe" if sys.platform == "win32" else "modot")
# Only what the system itself needs: no Python, no Godot, no modot settings.
clean = {k: v for k, v in os.environ.items() if not k.startswith(("MODOT", "PYTHON", "Python"))}
clean["PATH"] = os.environ.get("SystemRoot", "") + "\\System32" if sys.platform == "win32" else "/usr/bin:/bin"

with tempfile.TemporaryDirectory() as temp:
    game = Path(temp) / "game"
    shutil.copytree(Path(__file__).parent.parent / "tests/game", game)

    def modot(*words):
        done = subprocess.run([str(program), *words], cwd=game, env=clean, capture_output=True, text=True, timeout=300)
        print(words, "->", (done.stdout + done.stderr).strip()[:400], flush=True)
        return json.loads(done.stdout)

    print(subprocess.run([str(program), "--version"], env=clean, capture_output=True, text=True).stdout)
    assert modot("check")["ok"]
    assert "started" in modot("start", "--seed", "7")
    assert modot("play", "hold right 1s, wait 1s")["changed"]["x"] == [0.0, 120.0]
    assert modot("stop")["stopped"]
    built = modot("build", "--out", str(Path(temp) / "out"))["built"]
    assert all(entry["starts"] is True for entry in built.values()), built
    # A 3D game is played and built by the larger player and template.
    shutil.rmtree(game)
    shutil.copytree(Path(__file__).parent.parent / "tests/game3d", game)
    # The 3D programs have the renderers of the graphics card too, so scripts that use them are fine.
    (game / "on_the_card.gd").write_text(
        "extends Node\n\nfunc _ready() -> void:\n"
        "\tvar device := RenderingServer.get_rendering_device()\n"
        "\tvar format := RDTextureFormat.new()\n"
        "\tformat.usage_bits = RenderingDevice.TEXTURE_USAGE_SAMPLING_BIT\n"
        "\tvar code := RDShaderSPIRV.new()\n"
        "\tprint(device, format, code)\n")
    assert modot("check")["ok"]
    assert "started" in modot("start")
    assert modot("feel", "Main")["type"] == "Node3D"
    assert modot("stop")["stopped"]
    built = modot("build", "--out", str(Path(temp) / "out3d"))["built"]
    assert all(entry["starts"] is True for entry in built.values()), built

importer = next((folder / "engine").glob("modot-importer*"))
for words in (["--editor"], ["--project-manager"], []):
    opened = subprocess.run([str(importer), "--headless", *words], capture_output=True, text=True, timeout=60)
    assert opened.returncode != 0 and "not an editor" in opened.stdout, (words, opened.stdout, opened.stderr)
print("ok")
