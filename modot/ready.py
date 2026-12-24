"""Gets a project ready to run: imports new art and sound, and refuses to start broken scripts."""

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from .platform import ModotError, engine_folder, find_importer
from .session import check

IMPORTED = {".png", ".jpg", ".jpeg", ".webp", ".svg", ".bmp", ".tga", ".hdr", ".exr", ".wav", ".ogg", ".mp3",
            ".ttf", ".otf", ".woff", ".woff2", ".glb", ".gltf", ".fbx", ".obj", ".dae", ".blend", ".csv", ".po"}

# Art, sound and model formats that Godot has no importer for. Plain project files are not listed here.
UNKNOWN = {".psd", ".xcf", ".kra", ".aseprite", ".ase", ".blend1", ".mov", ".mp4", ".avi", ".mkv", ".flac",
           ".aif", ".aiff", ".m4a", ".3ds", ".max", ".ma", ".mb", ".c4d", ".ai", ".tiff", ".tif", ".gif", ".heic"}
LIST_CAP = 50


def files(project, folder=None):
    """Every file Godot would look at: nothing hidden, nothing in a folder with .gdignore or its own project.godot. Each file comes once,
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
    if any(e.name == ".gdignore" for e in entries) or real != root and any(e.name == "project.godot" for e in entries):
        return  # Godot skips these: hidden on purpose, or a project of its own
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


def _run_importer(project, stale):
    """Runs Godot's importer on the project and returns what it printed."""
    with tempfile.TemporaryDirectory(prefix="modot-import-") as folder:
        log = Path(folder) / "import.log"
        try:
            with log.open("wb") as out:
                subprocess.run([find_importer(), "--headless", "--path", str(project), "--import"],
                               stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, timeout=900)
        except subprocess.TimeoutExpired:
            raise ModotError("Godot spent 15 minutes importing and was stopped.",
                             files=_names(project, stale[:5])) from None
        return log.read_text(encoding="utf-8", errors="replace")


ANSI = re.compile(r"\x1b\[[0-9;]*m")
WORKING_ON = re.compile(r"^\[\s*\d+%\s*\]\s+reimport \|\s+(\S.*)$")
RES_PATH = re.compile(r"res://([^'\"\s]+)")
NOISE = ("Error importing", "Condition ", "Can't save empty resource")


def _made_from(project, candidates):
    """Maps every res:// path Godot names for a file, its own and those of what it imports it into, to the file."""
    names = {}
    for file in candidates:
        names[file.relative_to(project).as_posix()] = file
        note = file.with_name(file.name + ".import")
        if note.is_file():
            for made in re.findall(r'"res://(\.godot/imported/[^"]+)"', note.read_text(encoding="utf-8", errors="replace")):
                names[made] = file
    return names


def _import_errors(project, log, candidates):
    """What Godot said about each file: {file: (lines naming it, lines printed while it was being imported)}.
    Godot imports several files at once, so only the first kind is sure to be about that file."""
    by_name = {}
    for file in candidates:
        by_name.setdefault(file.name, []).append(file)
    known = _made_from(project, candidates)
    found, current = {}, None
    for line in ANSI.sub("", log).splitlines():
        working = WORKING_ON.match(line)
        if working:
            same = by_name.get(working[1].strip(), [])
            current = same[0] if len(same) == 1 else None
            continue
        if not line.startswith("ERROR:"):
            continue
        named = [known[m] for m in RES_PATH.findall(line) if m in known]
        owner = named[0] if named else current
        message = re.sub(r"[\x00-\x1f\x7f\ufffd]", "?", line.split(":", 1)[1].strip())  # a broken file's bytes
        if owner is None or message.startswith(NOISE):
            continue
        found.setdefault(owner, ([], []))[0 if named else 1].append(message)
    return found


def import_now(project, everything=False):
    """Imports now, and says which files Godot could not import. Without `everything` only what is stale."""
    began = time.monotonic()
    found = list(files(project))
    if engine_folder() and not os.environ.get("MODOT_GODOT"):
        refuse_3d(project, "standalone modot leaves out. Install Godot from https://godotengine.org/download "
                           "and set MODOT_GODOT to it.")
    importable = [f for f in found if f.suffix.lower() in IMPORTED]
    stale = [f for f in importable if _is_stale(project, f)]
    candidates = importable if everything else stale
    unknown = [f for f in found if f.suffix.lower() in UNKNOWN]
    scripts = _unknown_classes(project, [f for f in found if f.suffix == ".gd"])
    said = _import_errors(project, _run_importer(project, stale + scripts), candidates) if stale or scripts else {}
    failed = []
    for file in candidates:
        note = file.with_name(file.name + ".import")
        marked = note.is_file() and "valid=false" in note.read_text(encoding="utf-8", errors="replace")
        if marked or file in stale and _is_stale(project, file):  # Godot gave up on it, or made nothing of it
            named, nearby = said.get(file, ([], []))
            error = "; ".join(dict.fromkeys((named or nearby)[:2]))
            failed.append({"file": file.relative_to(project).as_posix(),
                           "error": error or "Godot could not import it. Replace the file, or fix it and delete its .import file."})
    result = {"ok": not failed, "imported": len(candidates) - len(failed), "failed": failed[:LIST_CAP],
              "unknown": _names(project, unknown[:LIST_CAP]), "seconds": round(time.monotonic() - began, 2)}
    if len(failed) > LIST_CAP:
        result["more_failed"] = len(failed) - LIST_CAP
    if len(unknown) > LIST_CAP:
        result["more_unknown"] = len(unknown) - LIST_CAP
    return result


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
