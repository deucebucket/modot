"""`modot build`: turns a project into games people can run, without the editor or export presets."""

import json
import os
import plistlib
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from . import __version__
from .platform import MAC, WINDOWS, ModotError, data_folder, engine_folder, find_importer, game_environment
from .session import read_errors

RELEASE = f"https://github.com/deucebucket/modot/releases/download/v{__version__}"
SYSTEMS = {"linux": "linux-x86_64", "linux-arm": "linux-arm64", "windows": "windows-x86_64", "macos": "macos-arm64"}
LEFT_OUT = "modot/*,tests/*,test/*,builds/*"  # bots and tests are for making the game, not playing it
DATA = "*.json,*.txt,*.csv,*.cfg,*.ini,*.xml,*.md"

PRESET = """[preset.0]

name="modot"
platform="Linux"
runnable=true
export_filter="all_resources"
include_filter={include}
exclude_filter={exclude}
script_export_mode=2

[preset.0.options]

binary_format/embed_pck=false
texture_format/s3tc_bptc=true
texture_format/etc2_astc=true
"""


def this_system():
    if WINDOWS:
        return "windows"
    if MAC:
        return "macos"
    return "linux-arm" if os.uname().machine in ("aarch64", "arm64") else "linux"


def template(system):
    """The program that will run the game: shipped with standalone modot, or downloaded once."""
    name = f"modot-template-{SYSTEMS[system]}.zip"
    for folder in filter(None, (engine_folder(), data_folder() / "templates" / __version__)):
        if (folder / name).is_file():
            return folder / name
    target = data_folder() / "templates" / __version__ / name
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(f".{os.getpid()}.part")
    try:
        with urllib.request.urlopen(f"{RELEASE}/{name}", timeout=60) as reply, open(partial, "wb") as out:
            shutil.copyfileobj(reply, out)
        partial.replace(target)
    except (urllib.error.URLError, TimeoutError) as error:
        raise ModotError(f"Could not download what {system} games need: {error}", url=f"{RELEASE}/{name}") from None
    finally:
        partial.unlink(missing_ok=True)
    return target


def _setting(project, key):
    text = (project / "project.godot").read_text(encoding="utf-8")
    found = re.search(rf'^{re.escape(key)}=(".*?(?<!\\\\)")', text, re.M | re.S)
    return json.loads(found[1]) if found else ""


def _filters(project):
    """What the project's own first export preset leaves in and out, if it has one."""
    presets = project / "export_presets.cfg"
    text = presets.read_text(encoding="utf-8") if presets.is_file() else ""
    own = {k: re.search(rf'^{k}_filter="(.*)"', text, re.M) for k in ("include", "exclude")}
    return (own["include"][1] if own["include"] and own["include"][1] else DATA,
            ",".join(filter(None, [LEFT_OUT, own["exclude"][1] if own["exclude"] else ""])))


def make_pack(project, pack):
    """Every resource of the game in one file. Works on a copy, so the project gains no presets."""
    with tempfile.TemporaryDirectory(prefix="modot-build-") as temp:
        copy, log = Path(temp) / "game", Path(temp) / "log"
        shutil.copytree(project, copy, ignore=shutil.ignore_patterns(".git", "builds"))  # keeps .godot, so nothing is imported twice
        include, exclude = _filters(project)
        (copy / "export_presets.cfg").write_text(
            PRESET.format(include=json.dumps(include), exclude=json.dumps(exclude)), encoding="utf-8")
        with open(log, "w") as out:
            try:
                subprocess.run([find_importer(), "--headless", "--path", str(copy), "--export-pack", "modot", str(pack)],
                               stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, timeout=900)
            except subprocess.TimeoutExpired:
                raise ModotError("Godot spent 15 minutes packing the game and was stopped.") from None
        if not pack.is_file() or not pack.stat().st_size:
            raise ModotError("Godot could not pack the game.", errors=read_errors(log))


def _unzip(archive, folder):
    """Unpacks an archive and keeps programs runnable, which Python's own unzipping does not."""
    with zipfile.ZipFile(archive) as source:
        for entry in source.infolist():
            path = Path(source.extract(entry, folder))
            if entry.external_attr >> 16 & 0o111 and path.is_file():
                path.chmod(0o755)


def _zip(folder, archive):
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as out:
        for path in sorted(folder.rglob("*")):
            out.write(path, Path(folder.name) / path.relative_to(folder))


def assemble(system, name, version, pack, out):
    """Puts the program and the pack together the way each system expects."""
    folder = out / f"{name}-{system}"
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    _unzip(template(system), folder)
    if system == "macos":
        contents = folder / f"{name}.app/Contents"
        (contents / "MacOS").mkdir(parents=True)
        (contents / "Resources").mkdir()
        program = contents / "MacOS" / name
        (folder / "game").rename(program)
        shutil.copy(pack, contents / "Resources" / f"{name}.pck")
        with open(contents / "Info.plist", "wb") as plist:
            plistlib.dump({"CFBundleExecutable": name, "CFBundleName": name, "CFBundlePackageType": "APPL",
                           "CFBundleIdentifier": f"game.{re.sub(r'[^a-z0-9]+', '-', name.lower())}",
                           "CFBundleShortVersionString": version, "CFBundleVersion": version,
                           "NSHighResolutionCapable": True}, plist)
        if MAC:
            subprocess.run(["codesign", "--force", "--deep", "-s", "-", str(folder / f"{name}.app")], capture_output=True)
    else:
        suffix = ".exe" if system == "windows" else ""
        program = folder / (name + suffix)
        (folder / f"game{suffix}").rename(program)
        shutil.copy(pack, folder / f"{name}.pck")
    archive = out / f"{name}-{system}.zip"
    archive.unlink(missing_ok=True)
    _zip(folder, archive)
    return program, archive


def try_out(program):
    """Starts the finished game without drawing for two seconds of play, away from the project."""
    with tempfile.TemporaryDirectory(prefix="modot-build-") as temp:
        log = Path(temp) / "log"
        with open(log, "w") as out:
            try:
                code = subprocess.run([str(program), "--headless", "--fixed-fps", "60", "--quit-after", "120"], cwd=temp,
                                      stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, timeout=60,
                                      env=game_environment()).returncode
            except subprocess.TimeoutExpired:
                code = "stuck"
        return code, read_errors(log)


def build(project, systems, out):
    unknown = [s for s in systems if s not in SYSTEMS]
    if unknown:
        raise ModotError(f"Can't build for {', '.join(unknown)}.", options=list(SYSTEMS))
    title = _setting(project, "config/name") or project.name
    name = re.sub(r"[^\w -]+", "", title).strip() or "game"
    version = _setting(project, "config/version") or "1.0"
    if out is None:
        out = project / "builds"
        out.mkdir(exist_ok=True)
        (out / ".gdignore").touch()  # or Godot would import the builds as part of the game
    out.mkdir(parents=True, exist_ok=True)
    result = {"built": {}}
    with tempfile.TemporaryDirectory(prefix="modot-pack-") as temp:
        pack = Path(temp) / "game.pck"
        make_pack(project, pack)
        for system in systems:
            program, archive = assemble(system, name, version, pack, out)
            entry = result["built"][system] = {
                "program": str(program), "zip": str(archive), "megabytes": round(archive.stat().st_size / 1e6, 1)}
            if system == this_system():
                code, errors = try_out(program)
                entry["starts"] = code == 0 and not errors
                if code:
                    entry["exit_code"] = code
                if errors:
                    entry["errors"] = errors
                if not entry["starts"]:
                    result["ok"] = False
            else:
                entry["starts"] = "not tried: this computer can't run it"
    return result
