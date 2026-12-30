"""`modot export`: a release build of one of the project's own export presets, made by a full Godot with Godot's
export templates. `modot build` is the other way, which needs neither presets nor templates."""

import contextlib
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from .platform import MAC, WINDOWS, ModotError, editor_config_dir, engine_folder, find_godot, game_environment
from .session import read_errors

# What each desktop platform's release template is called, inside Godot's export_templates/<version>/ folder.
TEMPLATES = {
    "Linux": lambda arch: f"linux_release.{arch}",
    "Windows Desktop": lambda arch: f"windows_release_{arch}.exe",
    "macOS": lambda arch: "macos.zip",
}
ENDINGS = {"Linux": lambda arch: f".{arch}", "Windows Desktop": lambda arch: ".exe", "macOS": lambda arch: ".zip"}
TEMPLATES["Linux/X11"], ENDINGS["Linux/X11"] = TEMPLATES["Linux"], ENDINGS["Linux"]  # the name before Godot 4.1
# Either file is the Android release template. A full install has the source zip; some have only the apk.
ANDROID_TEMPLATES = ("android_release.apk", "android_source.zip")
JAVA_SDK = "export/android/java_sdk_path"
ANDROID_SDK = "export/android/android_sdk_path"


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


def _portable_editor_data(godot):
    """editor_data beside a self-contained Godot, where it keeps both templates and editor settings."""
    beside = Path(godot).parent
    if (beside / "._sc_").is_file() or (beside / "_sc_").is_file():
        return beside / "editor_data"
    return None


def templates_folder(godot, version):
    """Where Godot looks for export templates of this version."""
    portable = _portable_editor_data(godot)
    if portable:  # a self-contained Godot keeps them beside it
        return portable / "export_templates" / version
    if WINDOWS:
        root = Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming") / "Godot"
    elif MAC:
        root = Path.home() / "Library/Application Support/Godot"
    else:
        root = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "godot"
    return root / "export_templates" / version


def _needed_template(preset, godot):
    """The template file the preset will use, whether it is there, and this Godot's version when one was
    read. The file is None when modot can't tell (other platforms): then Godot says so itself."""
    custom = preset["options"].get("custom_template/release", "")
    platform = preset.get("platform", "")
    if custom and platform != "Android":
        return Path(custom), Path(custom).is_file(), None
    version = godot_version(godot)
    if custom:
        return Path(custom), Path(custom).is_file(), version
    if platform == "Android":
        folder = templates_folder(godot, version)
        for name in ANDROID_TEMPLATES:
            file = folder / name
            if file.is_file():
                return file, True, version
        return folder / ANDROID_TEMPLATES[0], False, version
    name = TEMPLATES.get(platform)
    if name is None:
        return None, True, version
    file = templates_folder(godot, version) / name(preset["options"].get("binary_format/architecture", "x86_64"))
    return file, file.is_file(), version


def _missing_template(preset, template):
    android = preset.get("platform") == "Android"
    name = "android_release.apk or android_source.zip" if android else template.name
    raise ModotError(f"The export template {name} is missing, so the '{preset['name']}' preset can't be "
                     f"exported. Install Godot's export templates for this Godot (in the editor: Editor > Manage "
                     f"Export Templates), or unpack the export templates download, whose templates/ folder holds "
                     f"{'them' if android else 'it'}, into {template.parent}.", template=str(template))


def _editor_settings_name(version):
    """editor_settings-4.8.tres from a version string like 4.8.stable or 4.6.2.stable.mono."""
    numbers = re.match(r"(\d+)\.(\d+)", version or "")
    if not numbers:
        raise ModotError(f"Could not tell which editor settings file to use for Godot {version}.")
    return f"editor_settings-{numbers[1]}.{numbers[2]}.tres"


def _editor_settings_place(godot):
    """The directory of editor_settings-*.tres, and whether a copy can be shown to Godot through
    XDG_CONFIG_HOME. macOS, Windows and a self-contained Godot keep settings beside the export templates,
    so the file itself has to be patched and put back."""
    portable = _portable_editor_data(godot)
    if portable:
        return portable, False
    return editor_config_dir(), not (WINDOWS or MAC)


def _is_jdk(path):
    """True when `path` is a JDK directory: bin/java or bin/javac (Windows adds .exe)."""
    folder = Path(path) / "bin"
    return any((folder / name).is_file() for name in ("java", "javac", "java.exe", "javac.exe"))


def _directory(raw):
    raw = (raw or "").strip()
    if not raw:
        return None
    path = Path(raw)
    return path if path.is_absolute() else path.resolve()


def _jdk_from_environment():
    """JAVA_HOME when that directory is a JDK, otherwise the JDK of `javac` on PATH. Empty when neither is."""
    home = _directory(os.environ.get("JAVA_HOME", ""))
    if home is not None and _is_jdk(home):
        return str(home)
    javac = shutil.which("javac")
    if not javac:
        return ""
    folder = Path(javac).resolve().parent
    if folder.name.lower() != "bin" or not _is_jdk(folder.parent):
        return ""
    return str(folder.parent)


def _sdk_from_environment():
    """ANDROID_HOME, or else ANDROID_SDK_ROOT, when that directory exists."""
    for name in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        folder = _directory(os.environ.get(name, ""))
        if folder is not None and folder.is_dir():
            return str(folder)
    return ""


def _saved_setting(text, key):
    """The string saved for `key`, '' when the value is blank, or None when the key is absent."""
    match = re.search(rf"^{re.escape(key)}[ \t]*=[ \t]*(.*?)\s*$", text, re.M)
    if not match:
        return None
    raw = match.group(1).strip()
    quoted = re.fullmatch(r'"(?:\\.|[^"\\])*"', raw)
    if quoted:
        return re.sub(r"\\(.)", r"\1", raw[1:-1])
    return raw


def _godot_string(value):
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _set_saved(text, key, value):
    """Set `key` to `value` when it is missing or blank. Any other line stays as it was."""
    quoted = _godot_string(value)
    match = re.search(rf"^{re.escape(key)}[ \t]*=[ \t]*(.*)$", text, re.M)
    current = _saved_setting(text, key)
    if current is not None and current.strip():
        return text
    if match is None:
        if text and not text.endswith("\n"):
            text += "\n"
        return text + f"{key} = {quoted}\n"
    return text[:match.start(1)] + quoted + text[match.end():]


def _left_blank(text, key):
    value = _saved_setting(text, key)
    return value is None or not value.strip()


def _blank_android_paths(text):
    """Paths to write for keys the editor settings leave blank. Raises when one still can't be found.
    A path already saved is left as it is."""
    missing_java, missing_sdk = _left_blank(text, JAVA_SDK), _left_blank(text, ANDROID_SDK)
    java = _jdk_from_environment() if missing_java else ""
    sdk = _sdk_from_environment() if missing_sdk else ""
    if (missing_java and not java) or (missing_sdk and not sdk):
        lines = ["Godot has no Android path saved for this export."]
        if missing_java and not java:
            lines.append("Install a JDK and set JAVA_HOME to it (the folder that contains bin/javac), "
                         "or put javac on PATH.")
        if missing_sdk and not sdk:
            lines.append("Install the Android SDK and set ANDROID_HOME to that folder.")
        lines.append("Or set the paths in the editor under Export > Android.")
        raise ModotError(" ".join(lines))
    updates = {}
    if missing_java:
        updates[JAVA_SDK] = java
    if missing_sdk:
        updates[ANDROID_SDK] = sdk
    return updates


def _write_settings(path, text, updates):
    if not text:
        text = '[gd_resource type="EditorSettings" format=3]\n\n[resource]\n'
    for key, value in updates.items():
        text = _set_saved(text, key, value)
    if not text.endswith("\n"):
        text += "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@contextlib.contextmanager
def _export_environment(preset, godot, version):
    """The environment for the Godot export. An Android preset gets JDK and SDK paths for this run only."""
    if preset.get("platform") != "Android":
        yield game_environment()
        return
    directory, isolated = _editor_settings_place(godot)
    settings = directory / _editor_settings_name(version)
    text = settings.read_text(encoding="utf-8", errors="replace") if settings.is_file() else ""
    updates = _blank_android_paths(text)
    if not updates:
        yield game_environment()
        return
    # Linux can show Godot a copy: templates live under the data dir, not this config dir. Elsewhere the
    # settings file is in the same tree as the templates, so patch it and put the old bytes back. Never
    # point HOME or APPDATA at an empty directory, or the templates disappear.
    if isolated:
        temp = tempfile.TemporaryDirectory(prefix="modot-godot-config-")
        try:
            _write_settings(Path(temp.name) / "godot" / settings.name, text, updates)
            env = game_environment()
            env["XDG_CONFIG_HOME"] = temp.name
            yield env
        finally:
            temp.cleanup()
        return
    existed = settings.is_file()
    original = settings.read_bytes() if existed else None
    try:
        _write_settings(settings, text, updates)
        yield game_environment()
    finally:
        if existed:
            settings.write_bytes(original)
        elif settings.is_file():
            settings.unlink()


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
    template, there, version = _needed_template(preset, godot)
    if not there:
        _missing_template(preset, template)
    if out:
        target = Path(out).resolve()
    elif preset.get("export_path"):
        target = (project / preset["export_path"]).resolve()
    else:
        ending = ENDINGS.get(preset.get("platform", ""), lambda arch: "")
        target = project / "builds" / preset["name"] / (project.name + ending(preset["options"].get("binary_format/architecture", "x86_64")))
    with _export_environment(preset, godot, version) as env:
        if target.is_relative_to(project.resolve()) and not target.parent.exists():
            target.parent.mkdir(parents=True)
            (target.parent / ".gdignore").touch()  # the game must not import its own export
        target.parent.mkdir(parents=True, exist_ok=True)
        log = target.parent / f".{target.name}.export.log"
        with open(log, "w") as written:
            try:
                done = subprocess.run([godot, "--headless", "--path", str(project), "--export-release", preset["name"],
                                       str(target)], stdin=subprocess.DEVNULL, stdout=written, stderr=subprocess.STDOUT,
                                      timeout=1800, env=env)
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
