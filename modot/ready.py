"""Gets a project ready to run: imports new art and sound, and refuses to start broken scripts."""

import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path

from .platform import ModotError, engine_folder, find_importer
from .session import check

IMPORTED = {".png", ".jpg", ".jpeg", ".webp", ".svg", ".bmp", ".tga", ".hdr", ".exr", ".wav", ".ogg", ".mp3",
            ".ttf", ".otf", ".woff", ".woff2", ".glb", ".gltf", ".fbx", ".obj", ".dae", ".blend", ".csv", ".po"}


def files(project, folder=None):
    """Every file Godot would look at: nothing hidden, and nothing in a folder with .gdignore. Each file comes once,
    by its own path where it has one: links are followed only where they stay inside the project and lead to
    something not already listed, so a link can't lead out, round in a circle, or hide a file behind another name."""
    root = project.resolve()
    seen, links = set(), []
    yield from _walk(folder or project, root, seen, links)
    while links:
        link = links.pop(0)
        real = link.resolve()
        if not real.is_relative_to(root) or real in seen:
            continue
        if link.is_dir():
            yield from _walk(link, root, seen, links)
        elif link.is_file():
            seen.add(real)
            yield link


def _walk(folder, root, seen, links):
    real = folder.resolve()
    if real in seen:
        return
    seen.add(real)
    try:
        entries = sorted(folder.iterdir())
    except OSError:
        return
    if any(e.name == ".gdignore" for e in entries):
        return
    for entry in entries:
        if entry.name.startswith("."):
            continue
        if entry.is_symlink():
            links.append(entry)
        elif entry.is_dir():
            yield from _walk(entry, root, seen, links)
        elif entry.is_file():
            seen.add(entry.resolve())
            yield entry


def links_out(project):
    """Links in the project that lead out of it. modot leaves what is there alone, but Godot's own import follows them."""
    root, found = project.resolve(), []
    for at, folders, names in os.walk(project):
        folders[:] = [f for f in folders if not f.startswith(".")]
        for name in folders + names:
            entry = Path(at) / name
            if entry.is_symlink() and not entry.resolve().is_relative_to(root):
                found.append("res://" + entry.relative_to(project).as_posix())
    return found


def copy_project(project, target):
    """Copies a project, except its history and anything Godot was told to ignore, such as builds."""
    def skip(folder, names):
        return [n for n in names if n == ".git" or (Path(folder) / n / ".gdignore").is_file() and n != ".godot"]
    shutil.copytree(project, target, ignore=skip, ignore_dangling_symlinks=True)


def _is_stale(project, source):
    """True when Godot has not imported this version of a file."""
    note = source.with_name(source.name + ".import")
    if not note.is_file():
        return True
    text = note.read_text(encoding="utf-8", errors="replace")
    if re.search(r'^importer="(keep|skip)"', text, re.M) or "valid=false" in text:
        return False  # told not to, or it can't: trying again changes nothing
    made = re.findall(r'"res://(\.godot/imported/[^"]+)"', text)
    if not made:
        return False
    if any(not (project / path).is_file() for path in made):
        return True
    stamp = project / re.sub(r"(-[0-9a-f]{32})\..*$", r"\1.md5", made[0])
    if not stamp.is_file():
        return True
    if source.stat().st_mtime <= stamp.stat().st_mtime:
        return False
    known = re.search(r'source_md5="([0-9a-f]+)"', stamp.read_text())
    return not known or known[1] != hashlib.md5(source.read_bytes()).hexdigest()


def _unknown_classes(project, scripts):
    """Scripts with a class_name that Godot has not registered yet."""
    cache = project / ".godot/global_script_class_cache.cfg"
    known = cache.read_text(encoding="utf-8", errors="replace") if cache.is_file() else ""
    out = []
    for script in scripts:
        name = re.search(r"^class_name\s+(\w+)", script.read_text(encoding="utf-8", errors="replace"), re.M)
        if name and f'&"{name[1]}"' not in known:
            out.append(script)
    return out


# What the trimmed Godot can't load: 3D, and a few things Godot removes along with it.
CUT = r"\w+3D|WorldEnvironment|GridMap|\w+GI|ReflectionProbe|Decal|FogVolume|(?:Quad|Plane|Box|Sphere|Text|Prism|Torus|Point)Mesh"
IN_SCENE = re.compile(rf'^\[(?:node|sub_resource)\b[^\n]*\btype="({CUT})"', re.M)
IN_SCRIPT = re.compile(rf"^extends ({CUT})\b", re.M)


def refuse_3d(project, why):
    """Say so up front, instead of letting the game fail in odd ways."""
    names, uses = set(), []
    for file in files(project):
        pattern = {".gd": IN_SCRIPT, ".tscn": IN_SCENE, ".tres": IN_SCENE}.get(file.suffix)
        found = pattern and pattern.findall(file.read_text(encoding="utf-8", errors="replace"))
        if found:
            names.update(found)
            uses.append(file)
    if uses:
        raise ModotError(f"This game uses 3D parts of Godot, which {why}", uses=sorted(names)[:10],
                         files=_names(project, uses[:5]))


def import_new(project, everything=False):
    """Imports whatever changed since the last time. Returns those files, usually none."""
    if engine_folder() and not os.environ.get("MODOT_GODOT"):
        refuse_3d(project, "standalone modot leaves out. Install Godot from https://godotengine.org/download "
                           "and set MODOT_GODOT to it.")
    present = list(files(project))
    stale = [f for f in present if f.suffix.lower() in IMPORTED and _is_stale(project, f)]
    stale += _unknown_classes(project, [f for f in present if f.suffix == ".gd"])
    if not stale and not everything:
        return []
    try:
        subprocess.run([find_importer(), "--headless", "--path", str(project), "--import"], stdin=subprocess.DEVNULL,
                       capture_output=True, timeout=900)
    except subprocess.TimeoutExpired:
        raise ModotError("Godot spent 15 minutes importing and was stopped.", files=_names(project, stale)) from None
    return _names(project, stale)


def _names(project, found):
    return [f.relative_to(project).as_posix() for f in found]


def _fingerprint(project):
    seen = hashlib.sha256()
    for file in files(project):
        if file.suffix in (".gd", ".tscn", ".tres", ".godot"):
            stat = file.stat()
            seen.update(f"{file}:{stat.st_mtime_ns}:{stat.st_size}\n".encode())
    return seen.hexdigest()


def refuse_broken(project, folder):
    """Checks every script and scene, unless nothing changed since they were last fine."""
    note, now = folder / "checked", _fingerprint(project)
    if note.is_file() and note.read_text() == now:
        return
    result = check(project)
    if result["broken"]:
        raise ModotError("Not started: these files are broken. Fix them, or use `start --anyway`.",
                         broken=result["broken"], errors=result.get("errors", []))
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    note.write_text(now)
