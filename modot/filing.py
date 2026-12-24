"""`modot move`, `uses`, `unused` and `import`: what the editor's FileSystem and Import docks do."""

import json
import os
import re
import shutil
from pathlib import Path

from .make import resource_path
from .platform import ModotError
from .ready import IMPORTED, files, import_new, links_out

TEXT = {".tscn", ".tres", ".gd", ".godot", ".cfg", ".import", ".json", ".gdshader", ".gdshaderinc", ".csv", ".txt", ".cs"}
BINARY = {".scn", ".res"}
SIDECARS = (".import", ".uid")
# Paths relative to the file they are written in.
NEAR = re.compile(r"""(?:\b(?:preload|load)\(\s*|^\s*extends\s+|^\s*class_name\s+\w+\s+extends\s+|^\s*#include\s+)["'](?!res://|uid://|user://)([^"']+)["']""", re.M)


def _read(file):
    with open(file, encoding="utf-8", errors="surrogateescape", newline="") as text:
        return text.read()


def _write(file, text):
    with open(file, "w", encoding="utf-8", errors="surrogateescape", newline="") as out:
        out.write(text)


def _write_inside(project, file, text):
    """Writes only a file of the project itself: never through a link, never outside."""
    if file.is_symlink() or not file.resolve().is_relative_to(project.resolve()):
        raise ModotError(f"{file.name} would be written outside the project, so it was not.")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    with open(os.open(file, flags, 0o666), "w", encoding="utf-8", errors="surrogateescape", newline="") as out:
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
    return re.compile(re.escape(path) + (r"""(?=/|["'])""" if is_folder else r"(?![\w/-]|\.\w)"))


def _on_disk(project, path):
    """Checks the spelling too, which Windows and macOS don't, though the finished game will."""
    folder = project
    for part in filter(None, path[6:].split("/")):
        there = os.listdir(folder) if folder.is_dir() else []
        if part not in there:
            alike = [name for name in there if name.lower() == part.lower()]
            raise ModotError(f"No file {path}.", **({"alike": alike} if alike else {}))
        folder = folder / part
    return folder


def _generated(project, note):
    """What Godot made from an imported file: hidden copies, and translations beside a .csv. These get deleted, so
    a note that names anything else, such as a file outside the project, is refused."""
    made = re.findall(r'"res://([^"]+)"', "".join(re.findall(r"^(?:dest_files|files)=.*$", _read(note), re.M)))
    root = project.resolve()
    for path in made:
        real = (project / path).resolve() if ".." not in path.split("/") else project.parent  # never up a folder
        hidden = real.is_relative_to(root / ".godot" / "imported")
        translation = real.suffix == ".translation" and real.is_relative_to(root) and not real.is_relative_to(root / ".godot")
        if not (hidden or translation):
            raise ModotError(f"{resource_path(project, str(note))} says the import made res://{path}, which is not where "
                             "Godot puts what it imports. Nothing was changed. Delete the .import file to import again.")
    return made


def _warned(project, result):
    """Says so when links lead out of the project: modot leaves what is there alone, but Godot's own import doesn't."""
    out = links_out(project)
    if out:
        result["links_out"] = out
        result["warning"] = ("These links lead out of the project. modot doesn't follow them, but Godot's import does, "
                             "and may write .uid or .import files there.")
    return result


def _texts(project):
    return [f for f in files(project) if f.suffix in TEXT]


def move(project, old, new):
    into_folder = new.endswith(("/", "\\"))
    old, new = resource_path(project, old), resource_path(project, new)
    source, target = _on_disk(project, old), project / new[6:]
    only_case = target.exists() and target.samefile(source) and new != old  # Windows and macOS see one file
    if (target.is_dir() or into_folder) and not source.is_dir():
        target, new = target / source.name, resource_path(project, f"{new}/{source.name}")  # checked again
    if target.exists() and not only_case:
        raise ModotError(f"{new} already exists.")
    if source.is_dir() and target.is_relative_to(source):
        raise ModotError("A folder can't move into itself.")
    if source.name == "project.godot" or source == project:
        raise ModotError("project.godot marks where the project is, and has to stay.")
    is_folder = source.is_dir()
    inside = set(files(source)) if is_folder else {source}
    odd, renamed = [], {}
    for script in (f for f in _texts(project) if f.suffix in (".gd", ".gdshader", ".gdshaderinc")):
        for near in NEAR.findall(_read(script)):
            if (script in inside) != (_beside(script, near) in inside):
                odd.append(f"{resource_path(project, str(script))}: {near}")
    if odd:
        raise ModotError("These scripts load files by a path relative to themselves, which would break. "
                         "Write them as res:// paths first.", relative=odd)
    # What Godot made from the art is named after its old place, so it has to be made again.
    notes = {note: _generated(project, note) for note in inside | {source.with_name(source.name + ".import")}
             if note.suffix == ".import" and note.is_file()}
    gone = []
    for note, made_from in notes.items():
        for made in made_from:
            gone.append(project / made)
            if not made.startswith(".godot/"):  # text.en.translation, made from text.csv
                beside, stem = Path(made), Path(note.name[:-len(".import")]).stem
                name = beside.name.replace(stem, target.stem, 1) if not is_folder else beside.name
                where = target / note.parent.relative_to(source) if is_folder else target.parent
                renamed[f"res://{made}"] = "res://" + (where / name).relative_to(project).as_posix()
    sidecars = {} if is_folder else {source.with_name(source.name + end): target.with_name(target.name + end)
                                     for end in SIDECARS if source.with_name(source.name + end).is_file()}

    # A link that moves points somewhere else from its new place, maybe out of the project, so none may move.
    carried = [source, *sidecars]
    if is_folder:
        for at, folders, names in os.walk(source):
            carried += [Path(at) / n for n in folders + names]
    links = [resource_path(project, str(p.parent)) + "/" + p.name for p in carried if p.is_symlink()]
    if links:
        raise ModotError("This would move links, which would then point somewhere else. Move or remove them first.",
                         links=links)

    def after_move(file):
        if is_folder and file.is_relative_to(source):
            return target / file.relative_to(source)
        return target if file == source else sidecars.get(file, file)

    # Every change is worked out and checked before the first one is made, so a refusal leaves no half move.
    pattern, rewrites, changed = _pattern(old, is_folder), [], []
    for file in _texts(project):
        if file.is_symlink():  # what it points to is a file of the project, listed on its own
            continue
        text = _read(file)
        fixed = pattern.sub(lambda _: new, text)
        for before, after in renamed.items():
            fixed = fixed.replace(before, after)
        if fixed != text:
            place = after_move(file)
            shown = resource_path(project, str(place))
            rewrites.append((place, fixed))
            if file.suffix != ".import":
                changed.append(shown)
    unread = [resource_path(project, str(f)) for f in files(project)
              if f.suffix in BINARY and old.encode() in f.read_bytes()]
    try:
        for made in gone:
            made.unlink(missing_ok=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        if only_case:  # in two steps, or nothing happens
            shutil.move(source, source.with_name(source.name + ".moving"))
            shutil.move(source.with_name(source.name + ".moving"), target)
        else:
            shutil.move(source, target)
        for beside, there in sidecars.items():
            shutil.move(beside, there)
        for place, fixed in rewrites:
            _write_inside(project, place, fixed)
    except OSError as error:
        raise ModotError(f"The move stopped half done: {error.strerror or error} ({error.filename}). "
                         "Check the files named, and move the rest by hand.") from None
    result = {"moved": {old: new}, "updated": changed}
    if unread:
        result["note"] = "These binary files name the old path and could not be changed. Open and save them again as text."
        result["binary"] = unread
    import_new(project, everything=True)  # also tells Godot where its ids point now
    return _warned(project, result)


def _beside(script, near):
    """The file a script names by a path relative to itself. Not resolved: the project's own paths aren't either,
    and resolving would follow links, such as the temp folder on macOS."""
    return Path(os.path.normpath(script.parent / near))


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
                or other.suffix in (".gd", ".gdshader", ".gdshaderinc") and any(_beside(other, n) == file for n in NEAR.findall(text)):
            found.append(resource_path(project, str(other)))
    for other in files(project):
        if other.suffix in BINARY and other != file:
            held = other.read_bytes()
            if path.encode() in held or uid and uid.encode() in held:
                found.append(resource_path(project, str(other)))
    return found


def uses(project, name):
    path = resource_path(project, name)
    _on_disk(project, path)
    return _warned(project, {"file": path, "used_by": _users(project, path)})


def unused(project):
    kinds = IMPORTED | {".tscn", ".tres", ".gd", ".gdshader", ".scn", ".res"}
    found = [path for f in files(project) if f.suffix.lower() in kinds and f.relative_to(project).parts[0] not in
             ("addons", "modot", "tests", "test") and not _users(project, path := resource_path(project, str(f)))]
    return _warned(project, {"unused": found, "note": "Files a script finds by building the path itself can't be seen here. "
                                                      "Check before deleting."})


def _forget(project, note):
    """Makes Godot import the file again."""
    for made in _generated(project, note):
        if made.startswith(".godot/"):
            (project / made).unlink(missing_ok=True)


def _put_back(project, before):
    """The import settings as they were, imported again."""
    for note, text in before.items():
        _write(note, text)
        _forget(project, note)
    try:
        import_new(project)
    except ModotError:
        pass  # the settings are back; the next start imports again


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
        return _warned(project, {"import_settings": shown})
    for file, known in settings.items():
        wrong = [k for k in changes if k not in known]
        if wrong:
            raise ModotError(f"{resource_path(project, str(file))} has no import setting '{wrong[0]}'.", settings=known)
    before = {note: _read(note) for note in notes.values()}
    wanted, texts = {}, {}
    for file, note in notes.items():
        head, mark, tail = _read(note).partition("[params]")
        for key, value in changes.items():
            old = settings[file][key]
            if old.startswith('"') and not value.startswith('"'):
                value = json.dumps(value)
            if (old in ("true", "false")) != (value in ("true", "false")):
                raise ModotError(f"{key} is {old} now, so it can't become {value}.")
            number = r"-?\d+(\.\d+)?"
            if re.fullmatch(number, old) and not re.fullmatch(number, value):
                raise ModotError(f"{key} is a number, so it can't become {value}.")
            wanted[note, key] = value
            tail = re.sub(rf"^{re.escape(key)}=.*$", lambda _: f"{key}={value}", tail, flags=re.M)
        texts[note] = head + mark + tail
    for note in notes.values():
        _generated(project, note)  # checked before anything is written
    for note, text in texts.items():  # only once all of them are known to be good
        _write(note, text)
        _forget(project, note)
    try:
        import_new(project)
    except BaseException:
        _put_back(project, before)
        raise
    broken = {n for n in before if "valid=false" in _read(n)}
    for (note, key), value in wanted.items():
        now = dict(re.findall(r"^([\w/]+)=(.*)$", _read(note).partition("[params]")[2], re.M)).get(key)
        if now != value and not (now and re.fullmatch(r"-?[\d.]+", now) and float(now) == float(value)):
            broken.add(note)
    if broken:
        _put_back(project, before)
        raise ModotError("Godot could not import these with the new settings, so the old ones are back.",
                         files=[resource_path(project, str(f)) for f, n in notes.items() if n in broken])
    return _warned(project, {"changed": changes, "files": [resource_path(project, str(f)) for f in notes]})
