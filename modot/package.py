"""`modot build`: turns a project into games people can run, without the editor or export presets."""

import hashlib
import http.client
import json
import os
import plistlib
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from fnmatch import fnmatch
from pathlib import Path

from . import __version__
from .platform import (MAC, WINDOWS, ModotError, data_folder, engine_folder, find_godot, find_importer,
                       game_environment, uses_3d, card_renderers)
from . import icons
from . import web as web_build
from .ready import copy_project
from .session import project_renderer, read_errors

RELEASE = f"https://github.com/deucebucket/modot/releases/download/v{__version__}"
SYSTEMS = {"linux": "linux-x86_64", "linux-arm": "linux-arm64", "windows": "windows-x86_64", "macos": "macos-arm64"}
LEFT_OUT = "modot/*,tests/*,test/*"  # bots and tests are for making the game, not playing it
PACKING = zipfile.ZIP_DEFLATED
MADE_HERE = ".modot-build"  # marks folders that modot may replace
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
        return "macos" if os.uname().machine == "arm64" else None  # games are built for Apple's own chips
    return "linux-arm" if os.uname().machine in ("aarch64", "arm64") else "linux"


UNCHECKED = ("This release has no SHA256SUMS.txt, so the download could not be checked. "
             "It was used because of --allow-unchecked.")


def progress(text):
    """One short line on stderr, so a slow build can be told from a hang. stdout stays the one JSON answer."""
    print(f"modot build: {text}", file=sys.stderr, flush=True)


def _sum_of(name):
    """The SHA-256 the release lists for one of its files, or None when the release lists none at all."""
    try:
        with urllib.request.urlopen(f"{RELEASE}/SHA256SUMS.txt", timeout=60) as reply:
            text = reply.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise
    except urllib.error.URLError as error:
        if isinstance(error.reason, FileNotFoundError):  # a release served from a folder, as in the tests
            return None
        raise
    for line in text.splitlines():
        digest, _, file = line.strip().partition("  ")
        if file.lstrip("*") == name:
            return digest.lower()
    raise ModotError(f"The release's SHA256SUMS.txt doesn't list {name}, so it can't be checked. Not used.",
                     url=f"{RELEASE}/SHA256SUMS.txt")


def _sha256(path):
    made = hashlib.sha256()
    with open(path, "rb") as source:
        while chunk := source.read(1 << 20):
            made.update(chunk)
    return made.hexdigest()


def _fetch(url, partial):
    """Downloads to `partial` and returns its SHA-256."""
    made = hashlib.sha256()
    with urllib.request.urlopen(url, timeout=60) as reply, open(partial, "wb") as out:
        size = reply.headers.get("Content-Length")
        progress(f"downloading {url.rsplit('/', 1)[-1]}" + (f" ({int(size) / 1e6:.1f} MB)" if size and size.isdigit() else ""))
        while chunk := reply.read(1 << 20):
            made.update(chunk)
            out.write(chunk)
    return made.hexdigest()


def template(system, three_d=False, unchecked=False, notes=None):
    """The program that will run the game: shipped with standalone modot, or downloaded once and checked against
    the release's SHA256SUMS.txt. Games that use 3D get a larger one that has it. A kept download is checked again
    against the digest kept beside it each time it is used. Without a SHA256SUMS.txt, as in old releases, a download
    is used only when `unchecked`: it is kept apart, in unchecked/, read only then, and `notes` gets a warning."""
    name = f"modot-template{'3d' if three_d else ''}-{SYSTEMS[system]}.zip"
    shipped = engine_folder()
    if shipped and (shipped / name).is_file():
        return shipped / name
    folder = data_folder() / "templates" / __version__
    target, digest = folder / name, folder / f"{name}.sha256"
    if target.is_file() and digest.is_file() and _sha256(target) == digest.read_text().strip():
        return target
    target.unlink(missing_ok=True)  # changed since, or kept before digests were: it counts as unchecked
    digest.unlink(missing_ok=True)
    url = f"{RELEASE}/{name}"
    try:
        wanted = _sum_of(name)
    except (OSError, http.client.HTTPException) as error:
        raise ModotError(f"Could not download what {system} games need: {error}", url=f"{RELEASE}/SHA256SUMS.txt") from None
    if wanted is None:
        if not unchecked:
            raise ModotError(f"The release has no SHA256SUMS.txt, so {name} can't be checked. Not downloaded. "
                             "Use `build --allow-unchecked` to use it anyway.", url=url)
        if notes is not None:
            notes.append(UNCHECKED)
        target = folder / "unchecked" / name
        if target.is_file():
            return target
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(f".{os.getpid()}.part")
    try:
        got = _fetch(url, partial)
        if wanted is not None and got != wanted:
            raise ModotError(f"{name} doesn't match the release's SHA256SUMS.txt: changed or damaged on the way. "
                             "Not used.", file=name, url=url, expected=wanted, got=got)
        with zipfile.ZipFile(partial) as archive:  # a download that broke off must not be kept
            if archive.testzip():
                raise zipfile.BadZipFile("the download is damaged")
        partial.replace(target)
        if wanted is not None:
            digest.write_text(wanted + "\n")
    except (OSError, http.client.HTTPException, zipfile.BadZipFile) as error:
        raise ModotError(f"Could not download what {system} games need: {error}", url=url) from None
    finally:
        partial.unlink(missing_ok=True)
    return target


def _setting(project, key):
    text = (project / "project.godot").read_text(encoding="utf-8")
    found = re.search(rf'^{re.escape(key)}=("(?:\\.|[^"\\])*")', text, re.M | re.S)
    return json.loads(found[1], strict=False) if found else ""


def _filters(project):
    """What the project's own first export preset leaves in and out, if it has one."""
    presets = project / "export_presets.cfg"
    text = presets.read_text(encoding="utf-8") if presets.is_file() else ""
    own = {k: re.search(rf'^{k}_filter="(.*)"', text, re.M) for k in ("include", "exclude")}
    return tuple(",".join(filter(None, [ours, own[k][1] if own[k] else ""]))
                 for k, ours in (("include", DATA), ("exclude", LEFT_OUT)))


def use_opengl(project):
    """The small players only have Godot's Compatibility renderer. Returns the one the game had asked for."""
    file = project / "project.godot"
    text = file.read_text(encoding="utf-8")
    line = re.compile(r'^renderer/rendering_method(\.\w+)?="(.*)"\n?', re.M)
    wanted = next((m[2] for m in line.finditer(text) if not m[1]), "forward_plus")  # which is Godot's default
    text = line.sub("", text)
    setting = 'renderer/rendering_method="gl_compatibility"\n'
    if re.search(r"^\[rendering\]\n", text, re.M):
        text = re.sub(r"^\[rendering\]\n", lambda m: m[0] + "\n" + setting, text, count=1, flags=re.M)
    else:
        text = text.rstrip("\n") + "\n\n[rendering]\n\n" + setting
    file.write_text(text, encoding="utf-8")
    return wanted


def _leave_out(copy, patterns):
    """Takes what the pack leaves out from the copy itself, and from Godot's list of every file's uid, which goes
    into the pack whole: so the names of bots and tests don't ship with the game either."""
    patterns = [p.strip().removeprefix("res://") for p in patterns.split(",") if p.strip()]
    gone = set()
    for path in sorted(copy.rglob("*"), reverse=True):
        name = path.relative_to(copy).as_posix()
        if path.is_file() and not name.startswith(".godot/") and any(fnmatch(name, p) for p in patterns):
            path.unlink()
            gone.add("res://" + name)
    cache = copy / ".godot/uid_cache.bin"
    if not gone or not cache.is_file():
        return
    data, kept, at = cache.read_bytes(), [], 4
    try:
        for _ in range(struct.unpack_from("<I", data)[0]):
            uid, size = struct.unpack_from("<QI", data, at)
            path = data[at + 12:at + 12 + size]
            at += 12 + size
            if path.decode("utf-8") not in gone:
                kept.append(struct.pack("<QI", uid, size) + path)
    except (struct.error, UnicodeDecodeError):  # not the layout this was written for: Godot will make a new one
        cache.unlink()
        return
    cache.write_bytes(struct.pack("<I", len(kept)) + b"".join(kept))


def make_pack(project, pack, opengl=True):
    """Every resource of the game in one file. Works on a copy, so the project gains no presets. With `opengl`,
    the copy is set to the Compatibility renderer, for programs that have no other. Returns the renderer the game
    is set to."""
    with tempfile.TemporaryDirectory(prefix="modot-build-") as temp:
        copy, log = Path(temp) / "game", Path(temp) / "log"
        copy_project(project, copy)  # with .godot, so nothing is imported twice
        renderer = use_opengl(copy) if opengl else project_renderer(copy)
        include, exclude = _filters(project)
        _leave_out(copy, exclude)
        (copy / "export_presets.cfg").write_text(
            PRESET.format(include=json.dumps(include), exclude=json.dumps(exclude)), encoding="utf-8")
        progress("packing the game")
        with open(log, "w") as out:
            try:
                subprocess.run([find_importer(), "--headless", "--path", str(copy), "--export-pack", "modot", str(pack)],
                               stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, timeout=900)
            except subprocess.TimeoutExpired:
                raise ModotError("Godot spent 15 minutes packing the game and was stopped.") from None
        if not pack.is_file() or not pack.stat().st_size:
            raise ModotError("Godot could not pack the game.", errors=read_errors(log))
    return renderer


def _unzip(archive, folder):
    """Unpacks an archive and keeps programs runnable, which Python's own unzipping does not."""
    with zipfile.ZipFile(archive) as source:
        for entry in source.infolist():
            path = Path(source.extract(entry, folder))
            if entry.external_attr >> 16 & 0o111 and path.is_file():
                path.chmod(0o755)


def _zip(folder, archive, program):
    with zipfile.ZipFile(archive, "w") as out:
        for path in sorted(folder.rglob("*")):
            if path.name == MADE_HERE:
                continue
            entry = zipfile.ZipInfo.from_file(path, (Path(folder.name) / path.relative_to(folder)).as_posix())
            entry.compress_type = PACKING
            entry.create_system = 3  # says the permissions are Unix ones, even when packed on Windows
            if path == program:
                entry.external_attr = 0o100755 << 16
            if path.is_dir():
                out.writestr(entry, b"")
                continue
            with open(path, "rb") as source, out.open(entry, "w") as target:
                shutil.copyfileobj(source, target)


def assemble(system, name, version, pack, out, three_d=False, unchecked=False, notes=None, zipped=None, look=None):
    """Puts the program and the pack together the way each system expects. `look` is the game's icon and version
    details: {"pictures": {size: RGBA} or None, "description": text}."""
    look = look or {}
    pictures = look.get("pictures")
    progress(f"assembling the {system} game")
    folder = out / f"{name}-{system}"
    if folder.exists():
        if not (folder / MADE_HERE).is_file():
            raise ModotError(f"{folder} already exists and modot didn't make it. Move it, or use another --out.")
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    (folder / MADE_HERE).touch()
    _unzip(zipped or template(system, three_d, unchecked, notes), folder)
    if system == "macos":
        contents = folder / f"{name}.app/Contents"
        (contents / "MacOS").mkdir(parents=True)
        (contents / "Resources").mkdir()
        program = contents / "MacOS" / name
        (folder / "game").rename(program)
        shutil.copy(pack, contents / "Resources" / f"{name}.pck")
        details = {"CFBundleExecutable": name, "CFBundleName": name, "CFBundlePackageType": "APPL",
                   "CFBundleIdentifier": f"game.{re.sub(r'[^a-z0-9]+', '-', name.lower())}",
                   "CFBundleShortVersionString": version, "CFBundleVersion": version, "NSHighResolutionCapable": True}
        if pictures:
            (contents / "Resources" / f"{name}.icns").write_bytes(icons.icns(pictures))
            details["CFBundleIconFile"] = name
        with open(contents / "Info.plist", "wb") as plist:
            plistlib.dump(details, plist)
        if MAC:
            signed = subprocess.run(["codesign", "--force", "--deep", "-s", "-", str(folder / f"{name}.app")],
                                    capture_output=True, text=True)
            if signed.returncode:
                raise ModotError(f"macOS could not sign the game: {signed.stderr.strip()}")
    else:
        suffix = ".exe" if system == "windows" else ""
        program = folder / (name + suffix)
        (folder / f"game{suffix}").rename(program)
        shutil.copy(pack, folder / f"{name}.pck")
        if system == "windows":
            try:
                icons.set_resources(program, name, version, look.get("description"), icons.ico_images(pictures) if pictures else None)
            except ModotError as error:
                if notes is not None:
                    notes.append(f"The program's icon and version details were not set: {error}")
        else:
            (folder / f"{name}.desktop").write_text(icons.desktop_file(name, look.get("description"), bool(pictures)), encoding="utf-8")
            if pictures:
                (folder / f"{name}.png").write_bytes(icons.png(256, pictures[256]))
    archive = out / f"{name}-{system}.zip"
    archive.unlink(missing_ok=True)
    _zip(folder, archive, program)
    return program, archive


def try_out(program, *options):
    """Starts the finished game without drawing for two seconds of play, away from the project."""
    progress(f"trying {Path(program).name}")
    with tempfile.TemporaryDirectory(prefix="modot-build-") as temp:
        log = Path(temp) / "log"
        with open(log, "w") as out:
            try:
                env = game_environment()  # its saved files go in the temporary folder, not the player's own
                env["XDG_DATA_HOME"] = env["APPDATA" if WINDOWS else "HOME" if MAC else "XDG_DATA_HOME"] = temp
                code = subprocess.run([str(program), *options, "--headless", "--fixed-fps", "60", "--quit-after", "120"], cwd=temp,
                                      stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, timeout=60,
                                      env=env).returncode
            except subprocess.TimeoutExpired:
                code = "stuck"
        return code, read_errors(log)


def build(project, systems, out, unchecked=False, web=None):
    """`web` is None, or what `--web` asked for: {"threads": bool, "template": path or None, "check": bool}. 'web' among
    the `systems` asks for it with the defaults."""
    if "web" in systems:
        systems, web = [s for s in systems if s != "web"], web or {}
    unknown = [s for s in systems if s not in SYSTEMS]
    if unknown:
        raise ModotError(f"Can't build for {', '.join(unknown)}.", options=list(SYSTEMS))
    three_d = bool(uses_3d(project)[0])
    title = _setting(project, "config/name") or project.name
    name = re.sub(r"[^\w -]+", "", title).strip() or "game"
    version = _setting(project, "config/version") or "1.0"
    out = out or project / "builds"
    if out == project or out in project.parents:
        raise ModotError(f"--out can't be {out}, which holds the project itself.")
    if out.is_relative_to(project) and not (out / ".gdignore").is_file():
        # Godot must not see the builds as part of the game, but hiding a folder of the game would break it.
        if out.is_dir() and any(out.iterdir()):
            raise ModotError(f"{out} already has files of the game in it. Choose another folder with --out.")
        out.mkdir(parents=True, exist_ok=True)
        (out / ".gdignore").touch()
    out.mkdir(parents=True, exist_ok=True)
    result, notes = {"built": {}}, []
    with tempfile.TemporaryDirectory(prefix="modot-pack-") as temp:
        pack = Path(temp) / "game.pck"
        # The 3D templates draw with the game's own renderer, falling back to OpenGL on computers without Vulkan
        # (or Metal). The 2D ones, and 3D ones before 0.6, have OpenGL only: every system gets the same pack.
        programs = {system: template(system, three_d, unchecked, notes) for system in systems}
        opengl = web is not None or not all(card_renderers(program) for program in programs.values())  # the web has OpenGL only
        renderer = make_pack(project, pack, opengl)
        result["renderer"] = "gl_compatibility" if opengl else renderer
        if opengl and renderer != "gl_compatibility":
            result["note"] = (f"This game is set to the {renderer} renderer. The built game uses gl_compatibility, "
                              "which can look different. Set the project to it as well, so you see what players see.")
        look = {"pictures": None, "description": _setting(project, "config/description")}
        source = icons.icon_file(project, _setting(project, "config/icon"))
        if source:
            progress("drawing the icon")
            try:
                look["pictures"] = icons.render(project, source)
            except ModotError as error:
                notes.append(f"The icon {source.name} was not used: {error}")
        for system in systems:
            program, archive = assemble(system, name, version, pack, out, three_d, unchecked, notes, programs[system], look)
            entry = result["built"][system] = {
                "program": str(program), "zip": str(archive), "megabytes": round(archive.stat().st_size / 1e6, 1)}
            if system == this_system():
                code, errors = try_out(program)
                # The finished game leaves out many of Godot's checks, so also play its pack with them on.
                errors = errors or try_out(find_godot(project), "--main-pack", str(pack))[1]
                entry["starts"] = code == 0 and not errors
                if code:
                    entry["exit_code"] = code
                if errors:
                    entry["errors"] = errors
                if not entry["starts"]:
                    result["ok"] = False
            else:
                entry["starts"] = "not tried: this computer can't run it"
        if web is not None:
            progress("assembling the web game")
            folder, archive = web_build.assemble(name, title, pack, out, web.get("threads", False), web.get("template"),
                                                favicon=icons.png(64, look['pictures'][64]) if look['pictures'] else None)
            entry = result["built"]["web"] = {"folder": str(folder), "page": str(folder / "index.html"), "zip": str(archive),
                                              "megabytes": round(archive.stat().st_size / 1e6, 1),
                                              "threads": bool(web.get("threads")), "serve": f"modot serve {folder}"}
            if web.get("check", True):
                progress("trying it in a browser")
            entry.update(web_build.check(folder, project=project) if web.get("check", True) else {"starts": "not tried: --no-check"})
            if entry["starts"] is False:
                result["ok"] = False
    if notes:
        result["warnings"] = list(dict.fromkeys(notes))
    return result
