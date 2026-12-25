"""Gets a project ready to run: imports new art and sound, and refuses to start broken scripts."""

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path

from .platform import SCULTA_LINK, ModotError, files, find_importer, find_sculta
from .session import check

IMPORTED = {".png", ".jpg", ".jpeg", ".webp", ".svg", ".bmp", ".tga", ".hdr", ".exr", ".wav", ".ogg", ".mp3",
            ".ttf", ".otf", ".woff", ".woff2", ".glb", ".gltf", ".fbx", ".obj", ".dae", ".blend", ".csv", ".po"}

# Art, sound and model formats that Godot has no importer for. Plain project files are not listed here.
UNKNOWN = {".psd", ".xcf", ".kra", ".aseprite", ".ase", ".blend1", ".mov", ".mp4", ".avi", ".mkv", ".flac",
           ".aif", ".aiff", ".m4a", ".3ds", ".max", ".ma", ".mb", ".c4d", ".ai", ".tiff", ".tif", ".gif", ".heic"}
LIST_CAP = 50

# Models Godot has no importer for, which sculta turns into .glb, and models written as sculta scripts.
# (sculta writes STEP but doesn't read it, and reads .blend only through Blender, as Godot does.)
SCULTA_MODELS = {".stl", ".3mf", ".ply", ".off", ".usda", ".usdz", ".amf", ".x3d", ".wrl", ".vox"}
SCULTA_SCRIPT = ".sculta"
NEEDS_SCULTA = (f"These need sculta to become .glb files that Godot can import. It is a separate program (GPL-3.0): "
                f"install it from {SCULTA_LINK}, and put it on PATH or set MODOT_SCULTA.")


def made_by_sculta(source):
    """The .glb that sculta makes from a model or a script: beside it, with .glb after its whole name."""
    return source.with_name(source.name + ".glb")


def _sculta_stale(source):
    made = made_by_sculta(source)  # a link there is never taken as made: it is replaced
    return made.is_symlink() or not made.is_file() or made.stat().st_mtime < source.stat().st_mtime


def convert_models(project, everything=False):
    """Makes the .glb of each model Godot can't import, and of each .sculta script, when it is missing or older than
    its source (or, with `everything`, again). Says what it made, what failed, and what waits for sculta."""
    sources = [f for f in files(project) if f.suffix.lower() in SCULTA_MODELS or f.suffix == SCULTA_SCRIPT]
    stale = [f for f in sources if everything or _sculta_stale(f)]
    result = {"converted": [], "failed": [], "needs_sculta": []}
    if not stale:
        return result
    program = find_sculta(project)
    if program is None:
        result["needs_sculta"] = _names(project, stale)
        return result
    version = subprocess.run([program, "--version"], capture_output=True, text=True, timeout=30,
                             stdin=subprocess.DEVNULL).stdout.strip()
    result["sculta"] = version.removeprefix("sculta ").strip() or "unknown"
    for source in stale:
        name = source.relative_to(project).as_posix()
        error = _refers_outside(source, project) if source.suffix != SCULTA_SCRIPT else None
        if not error:
            error = _convert(program, project, source)
        if error:
            result["failed"].append({"file": name, "error": error})
        else:
            result["converted"].append({"file": name, "into": made_by_sculta(source).relative_to(project).as_posix()})
    return result


def _convert(program, project, source):
    """Has sculta make the .glb in a new hidden folder of its own, then moves it into place. Returns an error or None."""
    made = made_by_sculta(source)
    folder = Path(tempfile.mkdtemp(prefix=".modot-", dir=source.parent))  # Godot passes over hidden folders
    try:
        part = folder / made.name
        if source.suffix == SCULTA_SCRIPT:  # a script reads files of its own project only
            command = [program, "eval", "--scene", "--json", "--fs-root", str(project), "--out", str(part), str(source)]
        else:
            command = [program, "convert", "--json", str(source), str(part)]
        try:
            done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  timeout=300, stdin=subprocess.DEVNULL, cwd=folder)
        except subprocess.TimeoutExpired:
            return "sculta spent 5 minutes on it and was stopped"
        if done.returncode != 0:
            return _sculta_error(done)
        try:
            kind = os.lstat(part).st_mode
        except OSError:
            kind = 0
        if not stat.S_ISREG(kind):
            return "sculta said it was done, but made no plain .glb file"
        os.replace(part, made)  # a link already there is replaced, not followed
        return None
    finally:
        shutil.rmtree(folder, ignore_errors=True)


# sculta's convert can't be kept to the project as its scripts can (--fs-root), so a model that names any other file
# is checked before it is converted: only plain paths that stay in the project (or in the .usdz) pass.
OUTSIDE = ("refers to {what}, and sculta can't be kept to the project when it converts a model, so modot doesn't "
           "convert it. Keep what it uses in the project, named by a path without '..', or export it as .glb.")
USDA_ASSET = re.compile(r"@@@(.*?)@@@|@([^@\n]*)@")
VRML_URL = re.compile(r"\burl\s*(\[[^\]]*\]|\"[^\"]*\")")
X3D_URL = re.compile(r"\burl\s*=\s*(\"[^\"]*\"|'[^']*')")
QUOTED = re.compile(r'"([^"]*)"')


def _plain(reference):
    """A path that names a file without leaving where it starts: no scheme, drive, root or '..'."""
    parts = re.split(r"[/\\]", reference)
    return bool(reference) and not re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", reference) \
        and not reference.startswith(("/", "\\")) and ".." not in parts


def _refers_outside(source, project):
    """Why this model may not be converted, or None. Looks at every file name in it that sculta could open."""
    suffix = source.suffix.lower()
    if suffix not in (".usda", ".usdz", ".wrl", ".x3d", ".3mf", ".amf"):
        return None  # .stl, .ply, .off and .vox hold nothing but the model
    if zipfile.is_zipfile(source):  # .usdz and .3mf always, .amf sometimes
        with zipfile.ZipFile(source) as archive:
            members = {name.lstrip("/") for name in archive.namelist()}
            for member in sorted(members):
                lower = member.lower()
                if lower.endswith(".usdc"):
                    return OUTSIDE.format(what=f"what a binary USD layer ({member}) names, which can't be read here")
                if not lower.endswith((".usda", ".rels", ".model", ".xml", ".amf", ".x3d", ".wrl")):
                    continue
                text = archive.read(member).decode("utf-8", errors="replace")
                if "<!ENTITY" in text:
                    return OUTSIDE.format(what=f"an XML entity ({member}), which can name any file")
                if lower.endswith(".rels") and re.search(r"TargetMode\s*=\s*[\"']External", text):
                    return OUTSIDE.format(what=f"something outside the archive ({member})")
                for reference in _references(text, lower):
                    inner = (Path(member).parent / reference).as_posix()
                    if not _plain(reference) or inner not in members:
                        return OUTSIDE.format(what=f"{reference}, outside the archive ({member})")
        return None
    text = source.read_bytes().decode("utf-8", errors="replace")
    if "<!ENTITY" in text:
        return OUTSIDE.format(what="an XML entity, which can name any file")
    root = project.resolve()
    for reference in _references(text, suffix):
        if not _plain(reference) or not (source.parent / reference).resolve().is_relative_to(root):
            return OUTSIDE.format(what=f"{reference}, outside the project")
    return None


def _references(text, name):
    """The file names a model's text gives, by the kind of file it is."""
    if name.endswith((".usda", ".usd")):
        return [a if a is not None and a != "" else b for a, b in USDA_ASSET.findall(text)]
    if name.endswith(".wrl"):
        return [q for field in VRML_URL.findall(text) for q in QUOTED.findall(field)]
    if name.endswith(".x3d"):
        found = []
        for value in X3D_URL.findall(text):
            inner = value[1:-1]
            found += QUOTED.findall(inner) or inner.split()
        return found
    return []


def _sculta_error(done):
    for line in done.stdout.splitlines():
        try:
            said = json.loads(line)
        except ValueError:
            continue
        if isinstance(said, dict) and said.get("error"):
            return str(said["error"])
    lines = [line.strip() for line in (done.stderr + done.stdout).splitlines() if line.strip()]
    return (lines[-1] if lines else f"sculta stopped with exit status {done.returncode}").removeprefix("ERR: ")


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
    models = convert_models(project, everything)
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
    failed = models["failed"] + failed
    gone_wrong = {item["file"] for item in failed}
    result = {"ok": not failed, "imported": sum(f.relative_to(project).as_posix() not in gone_wrong for f in stale),
              "failed": failed[:LIST_CAP], "unknown": _names(project, unknown[:LIST_CAP]),
              "seconds": round(time.monotonic() - began, 2)}
    for key in ("converted", "sculta"):
        if models.get(key):
            result[key] = models[key]
    if models["needs_sculta"]:
        result["needs_sculta"] = {"files": models["needs_sculta"][:LIST_CAP], "how": NEEDS_SCULTA}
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
