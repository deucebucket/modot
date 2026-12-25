"""Whether a run of a workflow needs its heavy jobs, for the first, cheap job of engine.yml and test.yml.

A pull request's path filters look at the whole pull request, so a push that only changes text would start every
system again. Here, a push to a pull request (`synchronize`) skips the heavy jobs only when all of this is known:
- an earlier run of this workflow on this pull request concluded success with its heavy jobs really run (not
  itself skipped), on as many systems as this run would use (all four once the pull request is `ready`);
- this push's commit is that run's commit plus commits only (compare status `ahead`, `behind_by` 0: no force push);
- every file changed between the two, renamed files by their old name too, is text (Markdown, docs/, and what the
  workflow leaves out).
Every other event runs everything, and so does every doubt: an API error, a missing field, an unknown status, no
such run among the last few. This checks the tree that was tested against the tree pushed, so a chain of text-only
pushes is fine, and a code change anywhere since the green run is not.

Usage: python tools/ci_changes.py <engine|test>. Reads the event GitHub gives the job, asks GitHub's API (the job
needs `actions: read`), and writes heavy=true or heavy=false to $GITHUB_OUTPUT, saying why.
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
FILES = {"engine": "engine.yml", "test": "test.yml"}
LISTED = 300  # GitHub's compare API lists at most this many files
LOOK_BACK = 10  # earlier runs looked at, newest first, for a green one


def text_only(files, workflow):
    """Whether every one of these changed files is text for this workflow."""
    return bool(files) and all(any(fnmatch(name, pattern) for pattern in TEXT[workflow]) for name in files)


def changed_files(answer):
    """The files a compare answer lists, renamed ones by both names; None if it isn't a plain step forward."""
    if answer.get("status") != "ahead" or answer.get("behind_by") != 0:
        return None
    files = []
    for entry in answer["files"]:
        files.append(entry["filename"])
        if entry.get("previous_filename"):
            files.append(entry["previous_filename"])
    return files


def wide_enough(jobs, ready):
    """Whether a run really ran its heavy jobs, on every system when the pull request is ready."""
    ran = [job["name"].lower() for job in jobs if job["name"] != "changes" and job["conclusion"] == "success"]
    if not ran or any(job["conclusion"] not in ("success", "skipped") for job in jobs):
        return False
    return not ready or all(any(system in name for name in ran) for system in ("windows", "macos"))


def decide(event_name, event, api, workflow, run_id=None):
    """(heavy, why). `api(path)` answers GitHub's REST API with parsed JSON, or raises."""
    if event_name != "pull_request" or event.get("action") != "synchronize":
        return True, f"{event_name} {event.get('action') or ''}".strip() + ": everything runs"
    try:
        repository = event["repository"]["full_name"]
        pull = event["pull_request"]
        after, branch = pull["head"]["sha"], pull["head"]["ref"]
        ready = any(label["name"] == "ready" for label in pull.get("labels", []))
        runs = api(f"repos/{repository}/actions/workflows/{FILES[workflow]}/runs"
                   f"?branch={branch}&event=pull_request&per_page={LOOK_BACK + 1}")["workflow_runs"]
        for run in runs[:LOOK_BACK + 1]:  # newest first; this run itself, and any after it, aren't compared with
            if (run_id and run["id"] >= run_id) or run["status"] != "completed" or run["conclusion"] in ("cancelled", "skipped"):
                continue
            if run["conclusion"] != "success":
                return True, f"the last finished run ({run['id']}) didn't pass: everything runs"
            if not wide_enough(api(f"repos/{repository}/actions/runs/{run['id']}/jobs?per_page=100")["jobs"], ready):
                continue  # a text-only run itself, or one on fewer systems: look further back
            tested = run["head_sha"]
            files = changed_files(api(f"repos/{repository}/compare/{tested}...{after}"))
            if files is None:
                return True, f"{after[:7]} isn't {tested[:7]} plus commits (a force push?): everything runs"
            if len(files) >= LISTED:
                return True, f"{len(files)} files changed since {tested[:7]}, more than can be listed: everything runs"
            if not text_only(files, workflow):
                other = [name for name in files if not text_only([name], workflow)]
                return True, f"not only text changed since {tested[:7]}: {', '.join(other[:5])}"
            return False, (f"only text changed since {tested[:7]}, which run {run['id']} tested and passed "
                           f"({', '.join(files[:5])}): the heavy jobs are skipped")
        return True, f"no passed run among the last {LOOK_BACK} to compare with: everything runs"
    except Exception as error:  # every doubt runs everything
        return True, f"couldn't tell ({type(error).__name__}: {error}): everything runs"


def github_api(token):
    def api(path):
        request = urllib.request.Request(f"https://api.github.com/{path}",
                                         headers={"Accept": "application/vnd.github+json",
                                                  **({"Authorization": f"Bearer {token}"} if token else {})})
        with urllib.request.urlopen(request, timeout=30) as answer:
            return json.load(answer)
    return api


def main():
    workflow = sys.argv[1]
    path = os.environ.get("GITHUB_EVENT_PATH")
    event = json.load(open(path, encoding="utf-8")) if path else {}
    run_id = int(os.environ["GITHUB_RUN_ID"]) if os.environ.get("GITHUB_RUN_ID") else None
    heavy, why = decide(os.environ.get("GITHUB_EVENT_NAME", ""), event, github_api(os.environ.get("GH_TOKEN")),
                        workflow, run_id)
    print(why)
    for name in ("GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY"):
        if os.environ.get(name):
            with open(os.environ[name], "a", encoding="utf-8") as out:
                out.write(f"heavy={'true' if heavy else 'false'}\n" if name == "GITHUB_OUTPUT" else f"{why}\n")


if __name__ == "__main__":
    main()
