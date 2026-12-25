"""Whether a run of a workflow needs its heavy jobs, for the first, cheap job of engine.yml and test.yml.

A pull request's path filters look at the whole pull request, so a push that only changes text would start every
system again. Here, a push to a pull request (`synchronize`) whose changes since the push before are all text
(Markdown, docs/, and what the workflow leaves out) needs nothing heavy: the last run stands. Everything else does:
opening, `ready`, a run started by hand, a tag, and any push whose changes can't be listed (a force push whose
earlier commit is gone, or more files than the comparison lists).

Usage: python tools/ci_changes.py <engine|test>. Reads the event GitHub gives the job, asks GitHub's compare API,
and writes heavy=true or heavy=false to $GITHUB_OUTPUT, saying why.
"""

import json
import os
import sys
import urllib.request
from fnmatch import fnmatch

# What counts as text for each workflow: changes to these alone don't change what the workflow tests or builds.
TEXT = {
    "engine": ["*.md", "docs/*", "engine/measure.py"],
    "test": ["*.md", "docs/*"],
}
LISTED = 300  # GitHub's compare API lists at most this many files


def text_only(files, workflow):
    """Whether every one of these changed files is text for this workflow."""
    return bool(files) and all(any(fnmatch(name, pattern) for pattern in TEXT[workflow]) for name in files)


def decide(event_name, event, changed, workflow):
    """(heavy, why). `changed` gives the files changed between two commits, or None if they can't be listed."""
    if event_name != "pull_request" or event.get("action") != "synchronize":
        return True, f"{event_name} {event.get('action') or ''}".strip() + ": everything runs"
    before, after = event.get("before"), event.get("after")
    files = changed(before, after) if before and after and set(before) != {"0"} else None
    if files is None:
        return True, "the changes since the last push can't be listed: everything runs"
    if len(files) >= LISTED:
        return True, f"{len(files)} files changed, more than can be listed: everything runs"
    if not text_only(files, workflow):
        other = [name for name in files if not text_only([name], workflow)]
        return True, f"not only text changed since {before[:7]}: {', '.join(other[:5])}"
    return False, (f"only text changed since {before[:7]} ({', '.join(files[:5])}): the heavy jobs are skipped, "
                   "and the last run stands")


def compare(repository, token):
    def changed(before, after):
        request = urllib.request.Request(f"https://api.github.com/repos/{repository}/compare/{before}...{after}",
                                         headers={"Accept": "application/vnd.github+json",
                                                  **({"Authorization": f"Bearer {token}"} if token else {})})
        try:
            with urllib.request.urlopen(request, timeout=30) as answer:
                return [entry["filename"] for entry in json.load(answer).get("files", [])]
        except (OSError, ValueError, KeyError):
            return None
    return changed


def main():
    workflow = sys.argv[1]
    path = os.environ.get("GITHUB_EVENT_PATH")
    event = json.load(open(path, encoding="utf-8")) if path else {}
    heavy, why = decide(os.environ.get("GITHUB_EVENT_NAME", ""), event,
                        compare(os.environ.get("GITHUB_REPOSITORY", ""), os.environ.get("GH_TOKEN")), workflow)
    print(why)
    for name in ("GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY"):
        if os.environ.get(name):
            with open(os.environ[name], "a", encoding="utf-8") as out:
                out.write(f"heavy={'true' if heavy else 'false'}\n" if name == "GITHUB_OUTPUT" else f"{why}\n")


if __name__ == "__main__":
    main()
