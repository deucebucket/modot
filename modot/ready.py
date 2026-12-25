"""Gets a project ready to run: imports new art and sound, and refuses to start broken scripts."""

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from .platform import ModotError, files, find_importer
from .session import check

IMPORTED = {".png", ".jpg", ".jpeg", ".webp", ".svg", ".bmp", ".tga", ".hdr", ".exr", ".wav", ".ogg", ".mp3",
            ".ttf", ".otf", ".woff", ".woff2", ".glb", ".gltf", ".fbx", ".obj", ".dae", ".blend", ".csv", ".po"}

# Art, sound and model formats that Godot has no importer for. Plain project files are not listed here.
UNKNOWN = {".psd", ".xcf", ".kra", ".aseprite", ".ase", ".blend1", ".mov", ".mp4", ".avi", ".mkv", ".flac",
           ".aif", ".aiff", ".m4a", ".3ds", ".max", ".ma", ".mb", ".c4d", ".ai", ".tiff", ".tif", ".gif", ".heic"}
LIST_CAP = 50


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


def import_new(project, everything=False):
    """Imports whatever changed since the last time. Returns those files, usually none."""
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
NO_BLENDER = "Blender path is invalid or not set"  # Godot says so once, before it imports anything
BLENDER_NEEDED = ("Godot imports .blend files by running Blender, and no Blender is set. Install Blender and set "
                  "filesystem/import/blender/blender_path in Godot's editor settings, or export the model as .glb.")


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
    """Imports what is stale now, and says which files Godot could not import. With `everything` it also looks at
    every other importable file, and reports the ones that failed before."""
    began = time.monotonic()
    found = list(files(project))
    importable = [f for f in found if f.suffix.lower() in IMPORTED]
    stale = [f for f in importable if _is_stale(project, f)]
    candidates = importable if everything else stale
    unknown = [f for f in found if f.suffix.lower() in UNKNOWN]
    scripts = _unknown_classes(project, [f for f in found if f.suffix == ".gd"])
    log = _run_importer(project, stale + scripts) if stale or scripts else ""
    said = _import_errors(project, log, candidates)
    failed = []
    for file in candidates:
        note = file.with_name(file.name + ".import")
        marked = note.is_file() and "valid=false" in note.read_text(encoding="utf-8", errors="replace")
        if marked or file in stale and _is_stale(project, file):  # Godot gave up on it, or made nothing of it
            named, nearby = said.get(file, ([], []))
            error = "; ".join(dict.fromkeys((named or nearby)[:2]))
            if file.suffix.lower() == ".blend" and NO_BLENDER in log:
                error = BLENDER_NEEDED
            failed.append({"file": file.relative_to(project).as_posix(),
                           "error": error or "Godot could not import it. Replace the file, or fix it and delete its .import file."})
    gone_wrong = {item["file"] for item in failed}
    result = {"ok": not failed, "imported": sum(f.relative_to(project).as_posix() not in gone_wrong for f in stale),
              "failed": failed[:LIST_CAP], "unknown": _names(project, unknown[:LIST_CAP]),
              "seconds": round(time.monotonic() - began, 2)}
    if everything:
        result["checked"] = len(candidates)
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


RES_STRING = re.compile(r"""["']((?:res|uid)://[^"'\n]+)["']""")
WORD = re.compile(r"\b[A-Z_][A-Za-z0-9_]*\b")
CLASS_NAME = re.compile(r"^\s*class_name\s+(\w+)", re.M)
UID_OF = re.compile(r'^\[gd_(?:scene|resource)\b[^\]]*\buid="(uid://\w+)"', re.M)


def _setting(text, section, key):
    part = re.search(rf"^\[{section}\]$(.*?)(?=^\[|\Z)", text, re.M | re.S)
    found = part and re.search(rf'^{re.escape(key)}="([^"]*)"', part[1], re.M)
    return found[1] if found else None


def reached(project, scene=None):
    """The res:// files a game started with `scene` (else its main scene) can load: that scene, the autoloads, and
    whatever they name, as a path, a uid or a script's class_name, over and over. None when that can't be told
    from the text, as with binary scenes: then every file counts."""
    every = {"res://" + f.relative_to(project).as_posix(): f for f in files(project)}
    uids, classes = {}, {}
    for path, file in every.items():
        if file.suffix == ".uid":
            uids[file.read_text(encoding="utf-8", errors="replace").strip()] = path.removesuffix(".uid")
        elif file.suffix in (".tscn", ".tres"):
            head = UID_OF.search(file.read_text(encoding="utf-8", errors="replace")[:400])
            if head:
                uids[head[1]] = path
        elif file.suffix == ".gd":
            named = CLASS_NAME.search(file.read_text(encoding="utf-8", errors="replace"))
            if named:
                classes[named[1]] = path
    settings = (project / "project.godot").read_text(encoding="utf-8", errors="replace")
    start = scene or _setting(settings, "application", "run/main_scene")
    if not start:
        return None
    if not start.startswith(("res://", "uid://")):
        start = "res://" + start.lstrip("/")
    part = re.search(r"^\[autoload\]$(.*?)(?=^\[|\Z)", settings, re.M | re.S)
    waiting = [start, *(re.findall(r'^\w+="\*?([^"]+)"', part[1], re.M) if part else [])]
    seen = set()
    while waiting:
        name = waiting.pop()
        path = uids.get(name) if name.startswith("uid://") else name
        if path is None:
            if name == start:
                return None  # a uid that no file here claims
            continue  # scenes give the path beside each uid, and art keeps its uid in its .import
        if path in seen or path not in every:
            continue  # a missing file is Godot's to name when it is loaded
        seen.add(path)
        file = every[path]
        if file.suffix not in (".tscn", ".tres", ".gd", ".gdshader", ".json", ".cfg"):
            if file.suffix in (".scn", ".res"):
                return None
            continue  # art and sound name no scripts
        text = file.read_text(encoding="utf-8", errors="replace")
        waiting += RES_STRING.findall(text)
        if file.suffix == ".gd":
            waiting += [classes[w] for w in set(WORD.findall(text)) if w in classes]
    return seen


def refuse_broken(project, folder, scene=None):
    """Checks every script and scene, unless nothing changed since they were last fine. Refuses to start when a
    broken one is among what the game can load; returns the others, which are only worth a warning."""
    note, now = folder / "checked", _fingerprint(project)
    if note.is_file() and note.read_text() == now:
        return []
    result = check(project)
    if not result["broken"]:
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        note.write_text(now)
        return []
    used = reached(project, scene)
    stopping = [path for path in result["broken"] if used is None or path in used]
    if stopping:
        raise ModotError("Not started: these files are broken. Fix them, or use `start --anyway`.",
                         broken=stopping, errors=result.get("errors", []),
                         **({"broken_elsewhere": [p for p in result["broken"] if p not in stopping]}
                            if len(stopping) < len(result["broken"]) else {}))
    return result["broken"]
