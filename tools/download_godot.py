"""Downloads the official Godot zip for CI and checks it against the SHA-512 pinned here. A mismatch fails.

Usage: python tools/download_godot.py BUILD OUTFILE      (BUILD is e.g. linux.x86_64, macos.arm64, win64.exe)

The pins are the lines of the release's SHA512-SUMS.txt
(https://github.com/godotengine/godot/releases/download/<VERSION>/SHA512-SUMS.txt) for the files used. To move to a
new Godot version, change VERSION and every digest below, in one pull request (see docs/releasing.md).
"""

import hashlib
import sys
import urllib.request

VERSION = "4.8-stable"
PINS = {
    "linux.x86_64": "3b56f9fe8f0ea24c9af9ed820d6f7897664aef4aa0fba5fa8cfc2ed6022782bba1a7a1ca69b940e680b0e942b3e154c651db1609c9eb9c96f31f2fad8352193b",
    "linux.arm64": "c137be7214ece88592209cb92d9b6e23c841941a2ddd919469232cff6acd284d9122cdec958bc791277da62b0520d828c370894601cbffc087054bcfa90a289c",
    "macos.arm64": "3df1db4f3b3ecfaf9d759166e3129881a3cf88e3c2ad9190cbd6d7831c42826aa13aa468e71d83c27368c6fabd0f5689b6902ce3ce350e60a04ac081ae8991b5",
    "win64.exe": "77434f7784af1cdec189904028a8ba1fe491c101d95eed480f9fe09d960eb33c06bd1115b03f5ad70a644315973b869296eb1cc9b8be45940b0acce4a0dd9b7a",
}


def fetch(build, out, pins=None):
    pins = PINS if pins is None else pins
    if build not in pins:
        sys.exit(f"No SHA-512 is pinned for Godot build '{build}' in tools/download_godot.py.")
    name = f"Godot_v{VERSION}_{build}.zip"
    url = f"https://github.com/godotengine/godot/releases/download/{VERSION}/{name}"
    with urllib.request.urlopen(url, timeout=120) as r:
        data = r.read()
    got = hashlib.sha512(data).hexdigest()
    if got != pins[build]:
        sys.exit(f"CHECKSUM MISMATCH for {name}: expected SHA-512 {pins[build]}, got {got}. Not using the download.")
    with open(out, "wb") as f:
        f.write(data)
    print(f"{name}: SHA-512 matches the pin")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    fetch(sys.argv[1], sys.argv[2])
