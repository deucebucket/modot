"""`modot move`, `uses`, `unused` and `import`: what the editor's FileSystem and Import docks do."""

import json
import re
import shutil

from .make import resource_path
from .platform import ModotError
from .ready import IMPORTED, files, import_new

TEXT = {".tscn", ".tres", ".gd", ".godot", ".cfg", ".import", ".json", ".gdshader", ".gdshaderinc", ".csv", ".txt", ".cs"}
BINARY = {".scn", ".res"}
SIDECARS = (".import", ".uid")
NEAR = re.compile(r"""\b(?:preload|load)\(\s*["'](?!res://|uid://|user://)([^"']+)["']""")  # paths relative to the script


def _read(file):
    return file.read_text(encoding="utf-8", errors="surrogateescape")


def _write(file, text):
    with open(file, "w", encoding="utf-8", errors="surrogateescape", newline="") as out:
        out.write(text)


def _uid(file):
    """The id Godot may use for a file in place of its path."""
    for place in (file.with_name(file.name + ".uid"), file.with_name(file.name + ".import"), file):
        if place.is_file() and (place != file or file.suffix in (".tscn", ".tres")):
            found = re.search(r"uid://\w+", _read(place)[:2000])
            if found:
                return found[0]
    return None


def _pattern(path, is_folder):
    # The name must end there: res://a.png must not match res://a.png2 or res://a.png/b.
    return re.compile(re.escape(path) + ("(?=/)" if is_folder else r"(?![\w/-]|\.\w)"))


def _texts(project):
    return [f for f in files(project) if f.suffix in TEXT]


def move(project, old, new):
    old, new = resource_path(project, old), resource_path(project, new)
    source, target = project / old[6:], project / new[6:]
    if not source.exists():
        raise ModotError(f"No file {old}.")
    if target.is_dir() and not source.is_dir():
        target, new = target / source.name, f"{new}/{source.name}"
    if target.exists():
        raise ModotError(f"{new} already exists.")
    if source.is_dir() and target.is_relative_to(source):
        raise ModotError("A folder can't move into itself.")
    if source.name == "project.godot" or source == project:
        raise ModotError("project.godot marks where the project is, and has to stay.")
    is_folder = source.is_dir()
    inside = set(files(source)) if is_folder else {source}
    odd = []
    for script in (f for f in _texts(project) if f.suffix == ".gd"):
        for near in NEAR.findall(_read(script)):
            if script in inside or (script.parent / near).resolve() in inside:
                odd.append(f"{resource_path(project, str(script))}: {near}")
    if odd:
        raise ModotError("These scripts load files by a path relative to themselves, which would break. "
                         "Write them as res:// paths first.", relative=odd)
    # What Godot made from the art is named after its old place, so it has to be made again.
    for note in (f for f in inside | {source.with_name(source.name + ".import")} if f.suffix == ".import" and f.is_file()):
        for made in re.findall(r'"res://(\.godot/imported/[^"]+)"', _read(note)):
            (project / made).unlink(missing_ok=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(source, target)
    for end in SIDECARS if not is_folder else ():
        beside = source.with_name(source.name + end)
        if beside.is_file():
            shutil.move(beside, target.with_name(target.name + end))
    pattern, changed = _pattern(old, is_folder), []
    for file in _texts(project):
        text = _read(file)
        fixed = pattern.sub(lambda _: new, text)
        if fixed != text:
            _write(file, fixed)
            if file.suffix != ".import":
                changed.append(resource_path(project, str(file)))
    result = {"moved": {old: new}, "updated": changed}
    unread = [resource_path(project, str(f)) for f in files(project)
              if f.suffix in BINARY and old.encode() in f.read_bytes()]
    if unread:
        result["note"] = "These binary files name the old path and could not be changed. Open and save them again as text."
        result["binary"] = unread
    import_new(project, everything=True)  # also tells Godot where its ids point now
    return result


def _users(project, path):
    file = project / path[6:]
    pattern, uid = _pattern(path, file.is_dir()), _uid(file) if file.is_file() else None
    found = []
    for other in _texts(project):
        if other == file or other.suffix == ".import":
            continue
        text = _read(other)
        name = re.search(r"^class_name\s+(\w+)", _read(file), re.M) if file.suffix == ".gd" and file.is_file() else None
        if pattern.search(text) or uid and re.search(re.escape(uid) + r"\b", text) \
                or name and re.search(rf"\b{name[1]}\b", text) \
                or other.suffix == ".gd" and any((other.parent / n).resolve() == file for n in NEAR.findall(text)):
            found.append(resource_path(project, str(other)))
    return found


def uses(project, name):
    path = resource_path(project, name)
    if not (project / path[6:]).exists():
        raise ModotError(f"No file {path}.")
    return {"file": path, "used_by": _users(project, path)}


def unused(project):
    kinds = IMPORTED | {".tscn", ".tres", ".gd", ".gdshader", ".scn", ".res"}
    found = [path for f in files(project) if f.suffix.lower() in kinds and f.relative_to(project).parts[0] not in
             ("addons", "modot", "tests", "test") and not _users(project, path := resource_path(project, str(f)))]
    return {"unused": found, "note": "Files a script finds by building the path itself can't be seen here. Check before deleting."}


def imports(project, words):
    """Shows import settings, or changes them and imports again."""
    changes = dict(w.split("=", 1) for w in words if "=" in w)
    chosen = []
    for word in (w for w in words if "=" not in w):
        matching = set(project.glob(resource_path(project, word)[6:]))
        found = [f for f in files(project) if f in matching and f.suffix.lower() in IMPORTED]
        if not found:
            raise ModotError(f"No art, sound or font matches {word}.")
        chosen += found
    if not chosen:
        raise ModotError("Name the files, such as art/*.png.", examples=[
            "modot import art/hero.png", 'modot import "art/*.png" mipmaps/generate=true'])
    notes = {f: f.with_name(f.name + ".import") for f in dict.fromkeys(chosen)}
    missing = [resource_path(project, str(f)) for f, note in notes.items() if not note.is_file()]
    if missing:
        raise ModotError("Godot can't import these.", files=missing)
    settings = {f: dict(re.findall(r"^([\w/]+)=(.*)$", _read(n).partition("[params]")[2], re.M)) for f, n in notes.items()}
    if not changes:
        shown = {resource_path(project, str(f)): s for f, s in settings.items()}
        return {"import_settings": shown}
    for file, known in settings.items():
        wrong = [k for k in changes if k not in known]
        if wrong:
            raise ModotError(f"{resource_path(project, str(file))} has no import setting '{wrong[0]}'.", settings=known)
    for file, note in notes.items():
        head, mark, tail = _read(note).partition("[params]")
        for key, value in changes.items():
            old = settings[file][key]
            if old.startswith('"') and not value.startswith('"'):
                value = json.dumps(value)
            if (old in ("true", "false")) != (value in ("true", "false")):
                raise ModotError(f"{key} is {old} now, so it can't become {value}.")
            tail = re.sub(rf"^{re.escape(key)}=.*$", lambda _: f"{key}={value}", tail, flags=re.M)
        _write(note, head + mark + tail)
        for made in re.findall(r'"res://(\.godot/imported/[^"]+)"', head):
            (project / made).unlink(missing_ok=True)
    import_new(project)
    broken = [resource_path(project, str(f)) for f, n in notes.items() if "valid=false" in _read(n)]
    if broken:
        raise ModotError("Godot could not import these with the new settings.", files=broken)
    return {"changed": changes, "files": [resource_path(project, str(f)) for f in notes]}
