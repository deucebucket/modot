"""Everything that differs between computers: finding programs, folders, and invisible displays."""

import getpass
import hashlib
import os
import re
import select
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

WINDOWS = sys.platform == "win32"
MAC = sys.platform == "darwin"

NO_DRAWING = (
    "This needs a game that can draw. `modot start --draw window` works on any computer with a screen"
    + ("" if WINDOWS or MAC else "; installing Xvfb lets modot draw invisibly instead")
    + ". Then play to this point again. See docs/reference.md#pictures")


class ModotError(Exception):
    """A problem worth telling the agent about. `extra` is merged into the JSON output."""

    def __init__(self, message, **extra):
        super().__init__(message)
        self.extra = extra


def runnable(path):
    return path and os.path.isfile(path) and os.access(path, os.X_OK)


def data_folder():
    """Where people can put Godot and Xvfb if they are not installed system-wide."""
    if WINDOWS:
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "modot"
    if MAC:
        return Path.home() / "Library/Application Support/modot"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "modot"


def picture_folder():
    if WINDOWS:
        return data_folder() / "pictures"
    if MAC:
        return Path.home() / "Library/Caches/modot"
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "modot"


def editor_config_dir():
    """Where Godot keeps editor_settings-*.tres. On Linux that is the XDG config directory, separate from
    export templates. On macOS and Windows it is the same folder as the templates."""
    if WINDOWS:
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming") / "Godot"
    if MAC:
        return Path.home() / "Library/Application Support/Godot"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "godot"


def session_folder(project):
    """A private folder for one project's running game, which holds the token that commands it."""
    digest = hashlib.sha256(str(project).encode()).hexdigest()[:8]
    return _session_base() / f"{re.sub(r'[^A-Za-z0-9]+', '-', project.name)}-{digest}"


def _session_base():
    """The folder of all sessions: in a place only this user can write to, where possible."""
    user = re.sub(r"\W+", "_", getpass.getuser())
    if WINDOWS:  # the user's own temp folder, in their profile, which other users can't open
        return private_folder(Path(tempfile.gettempdir()) / f"modot-{user}")
    places = [Path(os.environ["XDG_RUNTIME_DIR"]) / f"modot-{user}"] if os.environ.get("XDG_RUNTIME_DIR") else []
    places.append((Path.home() / ("Library/Caches" if MAC else ".cache")) / "modot" / "sessions")
    places.append(Path(tempfile.gettempdir()) / f"modot-{user}")  # shared by everyone, so checked like the others
    for place in places:
        if not os.path.lexists(place):
            try:
                place.mkdir(parents=True, mode=0o700)
            except FileExistsError:
                pass  # made just now by someone else: checked below like any other
            except OSError:
                continue  # can't be made here, such as in a home folder that can't be written to
        return private_folder(place, fix=False)
    raise ModotError(f"Can't make a folder for the game's session in any of {', '.join(map(str, places))}.")


def private_folder(folder, fix=True):
    """Makes sure `folder` is a real folder of this user's that nobody else can write to, or refuses. Someone who
    made it first, or put a link in its place, could read or swap the token that commands the game. With `fix`,
    a folder of this user's that others may enter is closed to them."""
    if not os.path.lexists(folder):
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    if WINDOWS:
        return folder
    found = os.lstat(folder)
    why = ("is a link" if stat.S_ISLNK(found.st_mode) else "is not a folder" if not stat.S_ISDIR(found.st_mode)
           else "belongs to another user" if found.st_uid != os.getuid() else "")
    if not why and found.st_mode & 0o077:
        if not fix and found.st_mode & 0o022:
            why = "can be written to by other users"
        else:
            os.chmod(folder, 0o700)
    if why:
        raise ModotError(f"Not safe to keep a game's session in {folder}: it {why}. Remove it, or make it a folder "
                         f"of your own that only you can open (chmod 700), and try again.")
    return folder


def engine_folder():
    """The trimmed Godot that comes with standalone modot, or None for the add-on."""
    folder = os.environ.get("MODOT_ENGINE") or getattr(sys, "frozen", False) and Path(sys.executable).resolve().parent / "engine"
    return Path(folder) if folder else None


def find_importer():
    """The Godot that turns art into its own formats. In standalone modot that is a separate program."""
    folder = engine_folder()
    if folder and not os.environ.get("MODOT_GODOT"):
        return _engine_part(folder, "importer")
    return find_godot()


def _engine_part(folder, name):
    program = folder / (f"modot-{name}" + (".exe" if WINDOWS else ""))
    if not runnable(program):
        raise ModotError(f"{program} is missing. Unpack standalone modot again.")
    return str(program)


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


# What the small trimmed Godot leaves out: 3D, and a few things Godot removes along with it.
CUT = r"\w+3D|WorldEnvironment|GridMap|\w+GI|ReflectionProbe|Decal|FogVolume|(?:Quad|Plane|Box|Sphere|Text|Prism|Torus|Point)Mesh"
IN_SCENE = re.compile(rf'^\[(?:node|sub_resource)\b[^\n]*\btype="({CUT})"', re.M)
IN_SCRIPT = re.compile(rf"^extends ({CUT})\b", re.M)
MODELS = {".glb", ".gltf", ".fbx", ".blend", ".obj", ".dae"}


def uses_3d(project):
    """The 3D parts of Godot a project uses, and the files that use them: ({}, []) for a 2D game."""
    names, found = set(), []
    for file in files(project):
        suffix = file.suffix.lower()
        if suffix in MODELS:
            names.add("3D models")
            found.append(file)
            continue
        pattern = {".gd": IN_SCRIPT, ".tscn": IN_SCENE, ".tres": IN_SCENE}.get(suffix)
        used = pattern and pattern.findall(file.read_text(encoding="utf-8", errors="replace"))
        if used:
            names.update(used)
            found.append(file)
    return names, found


def find_godot(project=None):
    """The Godot that plays games. Standalone modot has two: a small one for 2D, and a larger one for games
    that use 3D, picked by what the project's scenes and scripts use."""
    chosen = os.environ.get("MODOT_GODOT")
    folder = engine_folder()
    if not chosen and folder:
        names, found = uses_3d(project) if project else ((), ())
        if not names:
            return _engine_part(folder, "player")
        program = folder / ("modot-player3d" + (".exe" if WINDOWS else ""))
        if not runnable(program):
            raise ModotError(f"This game uses 3D, and {program.name} is missing from {folder}. "
                             "Unpack the latest standalone modot again.",
                             uses=sorted(names)[:10], files=[f.relative_to(project).as_posix() for f in found[:5]])
        return str(program)
    if chosen and not runnable(chosen):
        raise ModotError(f"MODOT_GODOT is set to {chosen}, which is not a program that can be run.")
    candidates = [chosen, shutil.which("godot"), shutil.which("godot4")]
    if MAC:
        candidates += [str(root / "Applications/Godot.app/Contents/MacOS/Godot") for root in (Path("/"), Path.home())]
    # On Windows the _console build sorts last, and it is the one that can print errors.
    candidates += map(str, reversed(sorted((data_folder() / "godot").glob("Godot_v4*"))))
    for candidate in candidates:
        if runnable(candidate):
            return candidate
    raise ModotError("Godot not found. Put `godot` on PATH or set MODOT_GODOT to the program. "
                     "Download: https://godotengine.org/download "
                     "Or use standalone modot, which has its own: https://github.com/deucebucket/modot/releases")


SCULTA_LINK = "https://github.com/wrong-nebula/sculta"


def find_sculta(project=None):
    """sculta, which turns models Godot can't import, and models written as scripts, into .glb files: MODOT_SCULTA,
    then PATH, then modot's own folder, as a full path. None when it isn't installed. It is a separate program
    under the GPL-3.0, which modot runs and never ships."""
    chosen = os.environ.get("MODOT_SCULTA")
    if chosen:
        if not os.path.isabs(chosen):
            raise ModotError(f"MODOT_SCULTA must be a full path to the program, not {chosen}.")
        if not runnable(chosen):
            raise ModotError(f"MODOT_SCULTA is set to {chosen}, which is not a program that can be run.")
        return chosen
    exe = ".exe" if WINDOWS else ""
    return find_program("sculta", project, also=[str(data_folder() / "sculta" / ("sculta" + exe))])


def find_program(name, project=None, also=()):
    """A program on PATH (then in `also`), as a full path, or None. Relative PATH entries are passed over, and so is
    any program that is, or leads by links to, one in the current folder or in the project: that would be one the
    project brought along. On Windows the current folder isn't searched first."""
    here = Path.cwd().resolve()
    inside = [project.resolve()] if project else []

    def brought_along(candidate):
        for path in (Path(os.path.abspath(candidate)), Path(candidate).resolve()):
            if path.parent == here or any(path.is_relative_to(folder) for folder in inside):
                return True
        return False
    before = os.environ.get("NoDefaultCurrentDirectoryInExePath")
    if WINDOWS:
        os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"
    try:
        found = [shutil.which(name, path=folder) for folder in os.environ.get("PATH", "").split(os.pathsep)
                 if folder and os.path.isabs(folder)]
    finally:
        if WINDOWS and before is None:
            del os.environ["NoDefaultCurrentDirectoryInExePath"]
        elif WINDOWS:
            os.environ["NoDefaultCurrentDirectoryInExePath"] = before
    for candidate in [match for match in found if match] + list(also):
        if runnable(candidate) and not brought_along(candidate):
            return os.path.abspath(candidate)
    return None


def find_xvfb():
    """The invisible display for Linux, or None."""
    if WINDOWS or MAC:
        return None
    for candidate in [os.environ.get("MODOT_XVFB"), shutil.which("Xvfb"),
                      str(data_folder() / "xvfb/usr/bin/Xvfb")]:
        if runnable(candidate):
            return candidate
    return None


def drawing_mode(asked):
    """Settles 'auto': invisible drawing if possible, otherwise none. Never a surprise window."""
    asked = asked or os.environ.get("MODOT_DRAW") or "auto"
    if asked not in ("auto", "hidden", "window", "off"):
        raise ModotError(f"Can't draw with '{asked}'.", options=["auto", "hidden", "window", "off"])
    if asked == "auto":
        return "hidden" if find_xvfb() else "off"
    if asked == "hidden" and not find_xvfb():
        raise ModotError("Invisible drawing needs Xvfb, which is only for Linux. Use --draw window instead.")
    return asked


# Only a Godot that has the renderers of the graphics card (Forward+ and Mobile, through Vulkan or Metal) carries
# this class's name. modot's 2D programs don't have them, and nor did its 3D ones before 0.6.
CARD_RENDERERS_MARK = b"RDShaderSPIRV"
_card_renderers = {}


def card_renderers(program):
    """Whether this Godot program, or the one in this zip of a template, can draw with Forward+ and Mobile.
    It looks for a class name in the program itself, which takes a tenth of a second the first time."""
    program = Path(program)
    key = (str(program), program.stat().st_mtime_ns)
    if key not in _card_renderers:
        if program.suffix.lower() == ".zip":
            with zipfile.ZipFile(program) as archive:
                inside = [e for e in archive.infolist() if Path(e.filename).name.lower() in ("game", "game.exe")]
                _card_renderers[key] = bool(inside) and _has_mark(archive.open(inside[0]))
        else:
            with open(program, "rb") as source:
                _card_renderers[key] = _has_mark(source)
    return _card_renderers[key]


def _has_mark(source):
    tail = b""
    while block := source.read(1 << 22):
        if CARD_RENDERERS_MARK in tail + block:
            return True
        tail = block[-len(CARD_RENDERERS_MARK):]
    return False


def opengl_only(program):
    """Whether this Godot draws with OpenGL alone: modot's trimmed 2D programs, and its 3D ones before 0.6.
    A full Godot has every renderer."""
    trimmed = engine_folder() and not os.environ.get("MODOT_GODOT")
    return bool(trimmed) and not (program and card_renderers(program))


def drawing_options(mode, renderer, program=None):
    """Godot options for a drawing mode, for this Godot `program`."""
    if mode == "off":
        return ["--headless"]
    # Drawing only when asked keeps play fast.
    options = ["--audio-driver", "Dummy", "--disable-render-loop", "--disable-vsync"]
    if mode == "hidden":
        options += ["--display-driver", "x11"]
    # The game's own renderer, so pictures look the way players see them. Vulkan reaches the graphics card
    # even on the invisible display. Without a card the session falls back to OpenGL: see Session.start.
    # A trimmed Godot without Forward+ and Mobile would not start a game that asks for them.
    if renderer in ("compatibility", "potato") or opengl_only(program):
        options += ["--rendering-method", "gl_compatibility", "--rendering-driver", "opengl3"]
    return options


RENDERERS = {"forward_plus": "Forward+", "mobile": "Mobile", "gl_compatibility": "OpenGL (Compatibility)"}


def potato_asked():
    """`MODOT_POTATO` keeps potato mode on for every start."""
    return os.environ.get("MODOT_POTATO", "").lower() in ("1", "true", "yes", "on")


def eval_asked():
    """`MODOT_ALLOW_EVAL` lets every game modot starts take eval, debug and play --until, which run any code."""
    return os.environ.get("MODOT_ALLOW_EVAL", "").lower() in ("1", "true", "yes", "on")


# Libraries Godot opens on Linux to draw, by file: the package that has it on Debian and Ubuntu, on Fedora, and on
# Arch. Xvfb brings most of them. On Ubuntu 24.04, xvfb, libxcursor1 and libxi6 are all that modot start needs.
LIBRARIES = {
    "libXcursor.so.1": ("libxcursor1", "libXcursor", "libxcursor"),
    "libXi.so.6": ("libxi6", "libXi", "libxi"),
    "libXext.so.6": ("libxext6", "libXext", "libxext"),
    "libXrandr.so.2": ("libxrandr2", "libXrandr", "libxrandr"),
    "libXrender.so.1": ("libxrender1", "libXrender", "libxrender"),
    "libXinerama.so.1": ("libxinerama1", "libXinerama", "libxinerama"),
    "libX11.so.6": ("libx11-6", "libX11", "libx11"),
    "libxkbcommon.so.0": ("libxkbcommon0", "libxkbcommon", "libxkbcommon"),
    "libGL.so.1": ("libgl1", "libglvnd-glx", "libglvnd"),
    "libEGL.so.1": ("libegl1 libgl1-mesa-dri", "libglvnd-egl mesa-dri-drivers", "libglvnd mesa"),
}
# What Godot says when it can't open one: "Can't load XCursor dynamically."
GODOT_LIBRARY_NAMES = {"Xlib": "libX11.so.6", "XCursor": "libXcursor.so.1", "Xext": "libXext.so.6",
                       "Xinerama": "libXinerama.so.1", "Xrandr": "libXrandr.so.2", "Xrender": "libXrender.so.1",
                       "Xinput2": "libXi.so.6", "XKBcommon": "libxkbcommon.so.0", "EGL": "libEGL.so.1"}
INSTALLERS = (("apt", "apt install", "Debian, Ubuntu"), ("dnf", "dnf install", "Fedora"),
              ("pacman", "pacman -S", "Arch"))


def missing_libraries(*logs):
    """The system libraries the logs of a game or of Xvfb say could not be opened, and how to install them:
    {"missing": [...], "install": "apt install ..."}, or {} when nothing is missing or modot doesn't know the file."""
    text = ""
    for log in logs:
        try:
            text += Path(log).read_text(encoding="utf-8", errors="replace") + "\n"
        except OSError:
            pass
    found = [file or GODOT_LIBRARY_NAMES.get(name) for file, name in
             re.findall(r"(lib[\w+-]+\.so(?:\.\d+)*): cannot open shared object file|Can't load (\w+) dynamic", text)]
    missing = [name for name in dict.fromkeys(found) if name in LIBRARIES]
    if not missing or WINDOWS or MAC:
        return {}
    here = [i for i, (program, _, _) in enumerate(INSTALLERS) if shutil.which(program)]
    ways = [f"{INSTALLERS[i][1]} {' '.join(LIBRARIES[m][i] for m in missing)}"
            for i in (here[:1] or range(len(INSTALLERS)))]
    if not here:
        ways = [f"{way} ({INSTALLERS[i][2]})" for i, way in enumerate(ways)]
    return {"missing": missing, "install": "; ".join(ways)}


def missing_said(needed):
    """missing_libraries' answer in words, for an error."""
    many = len(needed["missing"]) > 1
    return (f"{', '.join(needed['missing'])} {'are' if many else 'is'} missing. "
            f"Install {'them' if many else 'it'}: {needed['install']}")


def start_display(log):
    """Starts an invisible display and returns (process, name). It closes itself after the game."""
    read_end, write_end = os.pipe()
    with open(log, "w") as out:
        process = subprocess.Popen(
            [find_xvfb(), "-displayfd", str(write_end), "-screen", "0", "2560x1440x24",
             "-nolisten", "tcp", "-terminate"],
            pass_fds=[write_end], stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
            start_new_session=True)
    os.close(write_end)
    with os.fdopen(read_end) as pipe:
        number = pipe.readline().strip() if select.select([pipe], [], [], 15)[0] else ""
    if not number:
        process.kill()
        process.wait()
        needed = missing_libraries(log)
        if needed:
            raise ModotError(f"The invisible display did not start: {missing_said(needed)}", log=str(log), **needed)
        raise ModotError(f"The invisible display did not start. Its log is {log}")
    return process, f":{number}"


def gone(pid, seconds=5):
    """Waits up to `seconds` for a process to end. True once it has, or if there was none."""
    if WINDOWS:
        kernel32, handle = _open_process(pid, 0x00100000)  # SYNCHRONIZE
        if not handle:
            return True
        try:
            return kernel32.WaitForSingleObject(handle, int(seconds * 1000)) == 0
        finally:
            kernel32.CloseHandle(handle)
    deadline = time.monotonic() + seconds
    while True:
        try:
            os.waitpid(pid, os.WNOHANG)  # a game this very process started stays listed until it is waited for
        except ChildProcessError:
            pass
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            return False  # someone else's process now has that number
        if _zombie(pid):
            return True  # ended, but nobody has waited for it (a container whose first process doesn't)
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)


def _zombie(pid):
    """True if the process has ended but is still listed because its parent hasn't waited for it."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        return stat.rpartition(")")[2].split()[0] == "Z"  # the name in front may hold spaces and brackets
    except (OSError, IndexError):
        pass
    try:
        listed = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    except OSError:
        return False
    return listed.returncode == 0 and listed.stdout.strip().startswith("Z")


def _open_process(pid, access):
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    return kernel32, kernel32.OpenProcess(access | 0x1000, False, pid)  # and PROCESS_QUERY_LIMITED_INFORMATION


def began(pid):
    """When a process began, to tell it from a later one given the same number: on Windows, where its command line
    can't be read. None elsewhere, or when there is no such process."""
    if not WINDOWS:
        return None
    import ctypes
    from ctypes import wintypes
    kernel32, handle = _open_process(pid, 0)
    if not handle:
        return None
    try:
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel32.GetProcessTimes(wintypes.HANDLE(handle), *map(ctypes.byref, times)):
            return None
        return times[0].dwHighDateTime << 32 | times[0].dwLowDateTime
    finally:
        kernel32.CloseHandle(handle)


def command_line(pid):
    """The command line a process was started with, or None where it can't be read (Windows)."""
    if WINDOWS:
        return None
    proc = Path(f"/proc/{pid}/cmdline")
    if proc.is_file():
        try:
            return proc.read_bytes().replace(b"\0", b" ").decode(errors="replace")
        except OSError:
            return ""
    listed = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True)
    return listed.stdout if listed.returncode == 0 else ""


def game_environment():
    """The environment for a game under test. Someone may be using this computer's controllers for
    something else, so the game sees none: it can't react to them or make them rumble."""
    return {**os.environ, "SDL_GAMECONTROLLER_IGNORE_DEVICES_EXCEPT": "0x0000/0x0000", "SDL_JOYSTICK_HIDAPI": "0"}


def _project_setting(project, section, key):
    text = (Path(project) / "project.godot").read_text(encoding="utf-8", errors="replace")
    part = re.search(rf"^\[{section}\]$(.*?)(?=^\[|\Z)", text, re.M | re.S)
    found = part and re.search(rf'^{re.escape(key)}=("(?:\\.|[^"\\])*"|\S+)', part[1], re.M)
    if not found:
        return ""
    value = found[1]
    return value[1:-1].replace('\\"', '"').replace("\\\\", "\\") if value.startswith('"') else value


def user_folder(project, data):
    """Where Godot puts a game's user:// when its data folder is `data`: app_userdata/<name> in Godot's own
    folder, or the project's custom folder."""
    name = _project_setting(project, "application", "config/name") or "[unnamed project]"
    data = Path(data) / "Library/Application Support" if MAC else Path(data)
    if _project_setting(project, "application", "config/use_custom_user_dir") == "true":
        name = _project_setting(project, "application", "config/custom_user_dir_name") or name
        place = data
    else:
        place = data / ("godot" if not (WINDOWS or MAC) else "Godot") / "app_userdata"
    return place / re.sub(r'[\\/:*?"<>|]', "_", name).strip()


def own_user_data(env, project, data, start_from=None):
    """Gives a game a user:// of its own: Godot keeps it in its data folder, which it takes from XDG_DATA_HOME
    (APPDATA on Windows, HOME's Library/Application Support on macOS), so pointing those at a fresh `data` for this
    game alone changes nothing else.
    `start_from`: a folder copied in first, for a game that needs saved files to begin with."""
    shutil.rmtree(data, ignore_errors=True)
    Path(data).mkdir(parents=True, exist_ok=True)
    env["XDG_DATA_HOME"] = str(data)
    if WINDOWS:
        env["APPDATA"] = str(data)
    if MAC:
        env["HOME"] = str(data)
    folder = user_folder(project, data)
    if start_from:
        if not Path(start_from).is_dir():
            raise ModotError(f"--user-data: {start_from} is not a folder.")
        shutil.copytree(start_from, folder, symlinks=True)
    else:
        folder.mkdir(parents=True)
    return folder


def detached():
    """Popen options that let the game outlive this command."""
    if WINDOWS:
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
    return {"start_new_session": True}


def find_browser(project=None):
    """A Chromium-based browser that can run headless, as a full path, or None: MODOT_BROWSER (a full path), then a known
    name on PATH, a Playwright download, or the usual place of Chrome or Edge on macOS and Windows. PATH is searched as
    for the other programs (find_program): a browser in the current folder or in the project is passed over, so a game
    can't bring its own."""
    chosen = os.environ.get("MODOT_BROWSER")
    if chosen:
        if not os.path.isabs(chosen):
            raise ModotError(f"MODOT_BROWSER must be a full path to the program, not {chosen}.")
        if not runnable(chosen):
            raise ModotError(f"MODOT_BROWSER is set to {chosen}, which is not a program that can be run.")
        return chosen
    cache = os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or (
        Path.home() / ("Library/Caches" if MAC else "AppData/Local" if WINDOWS else ".cache") / "ms-playwright")
    also = [str(p) for pattern in ("chromium-*/chrome-linux*/chrome", "chromium-*/chrome-mac*/Chromium.app/Contents/MacOS/Chromium",
                                   "chromium-*/chrome-win*/chrome.exe") for p in sorted(Path(cache).glob(pattern), reverse=True)]
    if MAC:
        also += ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Chromium.app/Contents/MacOS/Chromium"]
    if WINDOWS:
        for root in (os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)"), os.environ.get("LOCALAPPDATA")):
            if root:
                also += [str(Path(root) / "Google/Chrome/Application/chrome.exe"), str(Path(root) / "Microsoft/Edge/Application/msedge.exe")]
    names = ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "chrome", "msedge", "microsoft-edge")
    for name in names[:-1]:
        found = find_program(name, project)
        if found:
            return found
    return find_program(names[-1], project, also=also)
