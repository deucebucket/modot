"""Gathers the changelog entries of merged pull requests into CHANGELOG.md, for a release.

Each pull request adds its own file, changelog.d/<number>.md, holding its lines as they will read in CHANGELOG.md,
so two pull requests never change the same lines. A release runs

    python3 tools/gather_changelog.py 0.6.0

which puts a section `## 0.6.0` above the last release's, with every entry in the order of the pull requests'
numbers, and deletes the files it took. changelog.d/README.md stays.
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KEEP = "README.md"


def entries(folder):
    """The files of changelog.d by pull request number, with their text. A name that isn't a number is refused."""
    found = []
    for path in folder.glob("*.md"):
        if path.name == KEEP:
            continue
        if not re.fullmatch(r"\d+\.md", path.name):
            raise SystemExit(f"{path.relative_to(folder.parent)}: name it after the pull request, as 123.md")
        text = path.read_text(encoding="utf-8").strip()
        if not text:
            raise SystemExit(f"{path.relative_to(folder.parent)} is empty")
        found.append((int(path.stem), path, text))
    return sorted(found)


def gather(version, root=ROOT):
    changelog, folder = root / "CHANGELOG.md", root / "changelog.d"
    found = entries(folder)
    if not found:
        raise SystemExit("changelog.d holds nothing to release")
    text = changelog.read_text(encoding="utf-8")
    if re.search(rf"^## {re.escape(version)}$", text, re.M):
        raise SystemExit(f"CHANGELOG.md already has a section {version}")
    first = re.search(r"^## ", text, re.M)
    section = f"## {version}\n\n" + "\n".join(entry for _, _, entry in found) + "\n\n"
    text = text[:first.start()] + section + text[first.start():] if first else text.rstrip("\n") + "\n\n" + section
    changelog.write_text(text, encoding="utf-8")
    for _, path, _ in found:
        path.unlink()
    return [number for number, _, _ in found]


if __name__ == "__main__":
    if len(sys.argv) != 2 or not re.fullmatch(r"\d+\.\d+\.\d+", sys.argv[1]):
        raise SystemExit("usage: python3 tools/gather_changelog.py X.Y.Z")
    print(f"CHANGELOG.md: {sys.argv[1]} from pull requests {', '.join(map(str, gather(sys.argv[1])))}")
