"""Which test classes of tests/test_modot.py the four-system jobs of test.yml run, so none is left out by hand.

test.yml's steps run some classes in groups (playing, making, packaging, pictures, 3D), each named there. Every other
class runs in its last step, "Every other test class", which asks this script for them, unless SKIP below gives it
with the reason. So a new class runs on every system without anyone adding it anywhere.

This script also fails, naming it, when a step or SKIP names a class that doesn't exist, when a class is in two steps,
when a skipped class is also in a step, or when a skip has no reason: the list a step was written from has drifted.

Usage: python tools/test_classes.py  prints the rest, as unittest names on one line (nothing if there are none), or
the problems and exit status 1.
"""

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODULE = "tests.test_modot"

# Classes the four-system jobs leave out, each with its reason. The trimmed job runs every class all the same.
SKIP = {
    "Renderers": "compares a window with hidden drawing on a graphics card (MODOT_TEST_GPU); no hosted runner has one",
}


def test_classes(source):
    """The names of the unittest.TestCase classes in this source, in order."""
    found = []
    for node in ast.parse(source).body:
        if isinstance(node, ast.ClassDef) and any(ast.unparse(base) in ("unittest.TestCase", "TestCase")
                                                  for base in node.bases):
            found.append(node.name)
    return found


def named_in_steps(workflow):
    """The classes the `test` job's steps name, in order, with repeats."""
    job = re.search(r"^  test:\n(.*?)(?=^  \S)", workflow + "\n  end:\n", re.S | re.M)
    return re.findall(re.escape(MODULE) + r"\.(\w+)", job.group(1) if job else "")


def problems(classes, named, skip):
    found = []
    for name in sorted(set(named) - set(classes)):
        found.append(f"test.yml names {name}, which tests/test_modot.py doesn't have")
    for name in sorted(set(skip) - set(classes)):
        found.append(f"SKIP names {name}, which tests/test_modot.py doesn't have")
    for name in sorted({name for name in named if named.count(name) > 1}):
        found.append(f"test.yml runs {name} in more than one step")
    for name in sorted(set(skip) & set(named)):
        found.append(f"{name} is in SKIP and in a step of test.yml")
    for name, why in skip.items():
        if not why.strip():
            found.append(f"SKIP gives {name} without a reason")
    return found


def rest(classes, named, skip):
    """The classes no step names and SKIP doesn't leave out: the last step runs them."""
    return [name for name in classes if name not in named and name not in skip]


def main():
    classes = test_classes((ROOT / "tests/test_modot.py").read_text(encoding="utf-8"))
    named = named_in_steps((ROOT / ".github/workflows/test.yml").read_text(encoding="utf-8"))
    found = problems(classes, named, SKIP)
    if found:
        print("\n".join(found), file=sys.stderr)
        sys.exit(1)
    for name, why in SKIP.items():
        print(f"left out: {name}: {why}", file=sys.stderr)
    print(" ".join(f"{MODULE}.{name}" for name in rest(classes, named, SKIP)))


if __name__ == "__main__":
    main()
