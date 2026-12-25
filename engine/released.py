"""Takes one finished part of the trimmed Godot from the last release, when nothing it is built from has changed.

    python engine/released.py <player|player3d|importer|template|template3d> <system> [out]

It compares the files the part is built from (build.sh, cut.sh, the patch and the lists of options) with those of
the last release's tag. When they are all the same, it downloads the release's file that holds the part, checks it
against the release's SHA256SUMS.txt, and leaves the part in `out`, as engine/build.sh would. Anything else (a
changed file, no release, a missing file, a wrong checksum, no network) means the part must be compiled: it says
why and leaves `out` alone. In GitHub Actions it also writes taken=true or taken=false for the next steps.
Standard library only.
"""

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PARTS = ("player", "player3d", "importer", "template", "template3d")
LICENSES = ("GODOT_LICENSE.txt", "GODOT_COPYRIGHT.txt")


def inputs(what):
    """What the part is built from, as paths in the repository."""
    return [f"engine/{name}" for name in ("common.txt", "no-editor.patch", "cut.sh", "build.sh", f"{what}.txt")]


def git(*words):
    done = subprocess.run(["git", "-C", str(ROOT), *words], capture_output=True, text=True)
    return done.stdout.strip() if done.returncode == 0 else None


def fetch(url, token=None):
    request = urllib.request.Request(url, headers={"User-Agent": "modot-engine-build",
                                                   **({"Authorization": f"Bearer {token}"} if token else {})})
    with urllib.request.urlopen(request, timeout=120) as answer:
        return answer.read()


def unchanged_since(tag, what):
    """None when every input is as it was at `tag`, otherwise what differs. Compared as git stores them, so line
    endings that a checkout changed don't count."""
    if git("rev-parse", "--verify", "--quiet", f"refs/tags/{tag}") is None:
        git("fetch", "--quiet", "--depth=1", "origin", "tag", tag)
    differ = []
    for path in inputs(what):
        released = git("rev-parse", f"{tag}:{path}")
        here = git("hash-object", path) if (ROOT / path).is_file() else None
        if released is None or here is None or released != here:
            differ.append(path)
    return differ or None


def asset_for(what, system):
    if what.startswith("template"):
        return f"modot-{what}-{system}.zip"
    return f"modot-standalone-{system}.zip" if system.startswith("windows") else f"modot-standalone-{system}.tar.gz"


def unpack(what, system, data, name, out):
    """Puts the part's program and Godot's licenses in `out`, taking only those named files."""
    exe = ".exe" if system.startswith("windows") else ""
    if what.startswith("template"):
        wanted = {f"game{exe}": f"game{exe}", **{n: n for n in LICENSES}}
    else:
        folder = f"modot-standalone-{system}/engine/"
        wanted = {folder + f"modot-{what}{exe}": f"modot-{what}{exe}", **{folder + n: n for n in LICENSES}}
    found = {}
    if name.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for member in archive.namelist():
                if member.replace("\\", "/") in wanted:
                    found[wanted[member.replace("\\", "/")]] = archive.read(member)
    else:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
            for member in archive.getmembers():
                if member.isfile() and member.name in wanted:
                    found[wanted[member.name]] = archive.extractfile(member).read()
    missing = sorted(set(wanted.values()) - set(found))
    if missing:
        return f"{name} lacks {', '.join(missing)}"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    for file, content in found.items():
        (out / file).write_bytes(content)
        if not file.endswith(".txt"):
            (out / file).chmod(0o755)
    return None


def take(what, system, out, repository, token):
    """Returns (True, how) when the part is in `out`, or (False, why it must be compiled)."""
    try:
        release = json.loads(fetch(f"https://api.github.com/repos/{repository}/releases/latest", token))
    except Exception as error:  # no release yet, or no network: compile
        return False, f"no last release to take it from ({error})"
    tag = release["tag_name"]
    differ = unchanged_since(tag, what)
    if differ:
        return False, f"changed since {tag}: {', '.join(differ)}"
    name = asset_for(what, system)
    urls = {a["name"]: a["browser_download_url"] for a in release.get("assets", [])}
    if name not in urls or "SHA256SUMS.txt" not in urls:
        return False, f"{tag} has no {name if name not in urls else 'SHA256SUMS.txt'}"
    try:
        sums = fetch(urls["SHA256SUMS.txt"]).decode()  # public files: the token goes to the API only
        data = fetch(urls[name])
    except Exception as error:
        return False, f"could not download {name} from {tag} ({error})"
    expected = {line.split()[-1].lstrip("*"): line.split()[0] for line in sums.splitlines() if len(line.split()) == 2}
    if name not in expected:
        return False, f"{tag}'s SHA256SUMS.txt doesn't list {name}"
    got = hashlib.sha256(data).hexdigest()
    if got != expected[name]:
        return False, f"{name} from {tag} doesn't match its checksum: {got} against {expected[name]}"
    problem = unpack(what, system, data, name, out)
    if problem:
        return False, problem
    return True, f"taken from {tag}'s {name} (sha256 {got[:16]}…, checked); nothing it is built from changed"


def main():
    if len(sys.argv) not in (3, 4) or sys.argv[1] not in PARTS:
        raise SystemExit(__doc__)
    what, system = sys.argv[1], sys.argv[2]
    out = Path(sys.argv[3] if len(sys.argv) == 4 else "out").resolve()
    repository = os.environ.get("GITHUB_REPOSITORY", "deucebucket/modot")
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    taken, how = take(what, system, out, repository, token)
    print(("Not compiled: " if taken else "Compiling, because ") + how)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            output.write(f"taken={'true' if taken else 'false'}\n")


if __name__ == "__main__":
    main()
