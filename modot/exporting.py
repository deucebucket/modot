"""`modot export`: a release build of one of the project's own export presets, made by a full Godot with Godot's
export templates. `modot build` is the other way, which needs neither presets nor templates."""

import os
import re
import shutil
import subprocess
from pathlib import Path

from .platform import MAC, WINDOWS, ModotError, engine_folder, find_godot, game_environment
from .session import read_errors

# What each desktop platform's release template is called, inside Godot's export_templates/<version>/ folder.
TEMPLATES = {
    "Linux": lambda arch: f"linux_release.{arch}",
    "Windows Desktop": lambda arch: f"windows_release_{arch}.exe",
    "macOS": lambda arch: "macos.zip",
}
ENDINGS = {"Linux": lambda arch: f".{arch}", "Windows Desktop": lambda arch: ".exe", "macOS": lambda arch: ".zip"}
TEMPLATES["Linux/X11"], ENDINGS["Linux/X11"] = TEMPLATES["Linux"], ENDINGS["Linux"]  # the name before Godot 4.1


def presets(project):
    """The project's export presets, in order: each with its name, platform, export path and options."""
    file = project / "export_presets.cfg"
    if not file.is_file():
        return []
    found, current = {}, None
    for line in file.read_text(encoding="utf-8", errors="replace").splitlines():
        section = re.fullmatch(r"\[preset\.(\d+)(\.options)?\]", line.strip())
        if section:
            current = found.setdefault(int(section[1]), {"options": {}})
            current = current["options"] if section[2] else current
            continue
        pair = re.fullmatch(r'([\w/.-]+)\s*=\s*"((?:\\.|[^"\\])*)"', line.strip())
        if pair and current is not None:
            current[pair[1]] = pair[2].replace('\\"', '"').replace("\\\\", "\\")
    return [found[n] for n in sorted(found)]


def _editor():
    """A full Godot: only the editor exports. Standalone modot's own players can't."""
    if engine_folder() and not os.environ.get("MODOT_GODOT"):
        full = shutil.which("godot") or shutil.which("godot4")
        if not full:
            raise ModotError("Exporting needs a full Godot (the editor), and standalone modot has only its players. "
                             "Install Godot and set MODOT_GODOT to it, or use `modot build`, which needs no presets "
                             "or export templates.")
        return full
    return find_godot()


def godot_version(godot):
    """Like 4.6.2.stable, or 4.6.2.stable.mono: the name of Godot's folder of export templates for this Godot."""
    done = subprocess.run([godot, "--version"], capture_output=True, text=True, timeout=60, env=game_environment(),
                          stdin=subprocess.DEVNULL)
    found = re.search(r"(\d+\.\d+(?:\.\d+)?)\.(\w+)(\.mono)?", done.stdout)
    if not found:
        raise ModotError(f"Could not tell which Godot {godot} is.", said=done.stdout.strip()[-300:])
    return f"{found[1]}.{found[2]}{found[3] or ''}"


def templates_folder(godot, version):
    """Where Godot looks for export templates of this version."""
    beside = Path(godot).parent
    if (beside / "._sc_").is_file() or (beside / "_sc_").is_file():  # a self-contained Godot keeps them beside it
        return beside / "editor_data/export_templates" / version
    if WINDOWS:
        root = Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming") / "Godot"
    elif MAC:
        root = Path.home() / "Library/Application Support/Godot"
    else:
        root = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "godot"
    return root / "export_templates" / version


def _needed_template(preset, godot):
    """The template file the preset will use, and whether it is there. None when modot can't tell (other
    platforms): then Godot says so itself."""
    custom = preset["options"].get("custom_template/release", "")
    if custom:
        return Path(custom), Path(custom).is_file()
    name = TEMPLATES.get(preset.get("platform", ""))
    if name is None:
        return None, True
    version = godot_version(godot)
    file = templates_folder(godot, version) / name(preset["options"].get("binary_format/architecture", "x86_64"))
    return file, file.is_file()


def export(project, name=None, out=None, scene=None):
    """Exports one preset, the first if `name` is None, as a release build."""
    known = presets(project)
    if not known:
        raise ModotError("This project has no export presets. Add one in Godot's editor (Project > Export), or use "
                         "`modot build`, which needs none.")
    preset = next((p for p in known if p.get("name") == name), None) if name else known[0]
    if preset is None:
        raise ModotError(f"No export preset is called '{name}'.", presets=[p.get("name") for p in known])
    if scene:
        scene = scene if scene.startswith(("res://", "uid://")) else "res://" + scene.lstrip("/")
        if scene.startswith("res://") and not (project / scene.removeprefix("res://")).is_file():
            raise ModotError(f"{scene} is not in the project.")
    if scene and preset.get("platform") == "macOS":
        raise ModotError("--scene writes an override.cfg beside the program, which a macOS app doesn't read. "
                         "Set the main scene in the project instead.")
    godot = _editor()
    template, there = _needed_template(preset, godot)
    if not there:
        raise ModotError(f"The export template {template.name} is missing, so the '{preset['name']}' preset can't be "
                         f"exported. Install Godot's export templates for this Godot (in the editor: Editor > Manage "
                         f"Export Templates), or unpack the export templates download, whose templates/ folder holds "
                         f"it, into {template.parent}.", template=str(template))
    if out:
        target = Path(out).resolve()
    elif preset.get("export_path"):
        target = (project / preset["export_path"]).resolve()
    else:
        ending = ENDINGS.get(preset.get("platform", ""), lambda arch: "")
        target = project / "builds" / preset["name"] / (project.name + ending(preset["options"].get("binary_format/architecture", "x86_64")))
    if target.is_relative_to(project.resolve()) and not target.parent.exists():
        target.parent.mkdir(parents=True)
        (target.parent / ".gdignore").touch()  # the game must not import its own export
    target.parent.mkdir(parents=True, exist_ok=True)
    log = target.parent / f".{target.name}.export.log"
    with open(log, "w") as written:
        try:
            done = subprocess.run([godot, "--headless", "--path", str(project), "--export-release", preset["name"],
                                   str(target)], stdin=subprocess.DEVNULL, stdout=written, stderr=subprocess.STDOUT,
                                  timeout=1800, env=game_environment())
        except subprocess.TimeoutExpired:
            raise ModotError("Godot spent 30 minutes exporting and was stopped.", log=str(log)) from None
    if done.returncode or not target.is_file():
        raise ModotError(f"Godot could not export the '{preset['name']}' preset.", errors=read_errors(log)[:20],
                         log=str(log))
    log.unlink()
    result = {"exported": str(target), "megabytes": round(target.stat().st_size / 1e6, 1), "preset": preset["name"],
              "platform": preset.get("platform", "")}
    pack = target.with_suffix(".pck")
    if pack.is_file() and pack != target:
        result["pck"] = str(pack)
        result["megabytes"] = round((target.stat().st_size + pack.stat().st_size) / 1e6, 1)
    if scene:
        # A release build takes no scene on its command line, but reads override.cfg beside its program.
        override = target.parent / "override.cfg"
        override.write_text(f'[application]\n\nrun/main_scene="{scene}"\n', encoding="utf-8")
        result["override"] = str(override)
    return result
