"""Installs sculta for modot's tests in CI: the release named here, for this system, taken only with the digest
written here. sculta (https://github.com/wrong-nebula/sculta) is a separate program under the GPL-3.0, which modot
runs when it's installed and never ships.

Usage: python tools/install_sculta.py FOLDER. Unpacks sculta into FOLDER, and puts FOLDER on the PATH of the
following steps when run in GitHub Actions.
"""

import hashlib
import io
import os
import platform
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

VERSION = "v0.5.1"
# Each archive's SHA-256, from the release's .sha256 files, checked by hand against the downloads.
ARCHIVES = {
    ("linux", "x86_64"): ("sculta-linux-x86_64-musl.tar.gz",
                          "21dab1a66b001a521b266c1b82877d50501f5e684f0ff15185d5ae989104d10d"),
    ("linux", "aarch64"): ("sculta-linux-aarch64-musl.tar.gz",
                           "0e2cc8826fbde80d574904ae45d0b5c75a0caa07cf60f386275ad9edf77e4a6f"),
    ("darwin", "arm64"): ("sculta-macos-aarch64.tar.gz",
                          "2b716db7aa8a5c8d9ea62dedef3061edc72f3fa901c6db7712acef8a886c61db"),
    ("win32", "amd64"): ("sculta-windows-x86_64.zip",
                         "34cb428eb7bfc8f0e9391e2efd12511395beeaa3183711d9cf2ead05947faf47"),
}


def main():
    folder = Path(sys.argv[1]).resolve()
    machine = platform.machine().lower()
    key = (sys.platform, {"arm64": "aarch64"}.get(machine, machine) if sys.platform == "linux" else machine)
    if key not in ARCHIVES:
        sys.exit(f"No sculta {VERSION} archive is known here for {key}.")
    name, digest = ARCHIVES[key]
    url = f"https://github.com/wrong-nebula/sculta/releases/download/{VERSION}/{name}"
    with urllib.request.urlopen(url, timeout=120) as answer:
        data = answer.read()
    got = hashlib.sha256(data).hexdigest()
    if got != digest:
        sys.exit(f"{name} has SHA-256 {got}, not {digest}: not installed.")
    folder.mkdir(parents=True, exist_ok=True)
    program = "sculta.exe" if sys.platform == "win32" else "sculta"
    if name.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            (folder / program).write_bytes(archive.read(program))
    else:
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            (folder / program).write_bytes(archive.extractfile(program).read())
        (folder / program).chmod(0o755)
    print(f"sculta {VERSION} ({name}, SHA-256 checked) in {folder}")
    if os.environ.get("GITHUB_PATH"):
        with open(os.environ["GITHUB_PATH"], "a", encoding="utf-8") as path:
            path.write(f"{folder}\n")


if __name__ == "__main__":
    main()
