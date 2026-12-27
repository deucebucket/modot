# Making a release

1. The version goes in `modot/__init__.py` (pyproject.toml reads it from there), and `CHANGELOG.md` gets its section,
   in one pull request. The section is made from the files in `changelog.d/`, which each pull request added:
   `python3 tools/gather_changelog.py X.Y.Z` writes `## X.Y.Z` above the last release, in the order of the pull
   requests, and deletes the files it took. Read it through and edit it there before committing.
2. After it is merged, push the tag `vX.Y.Z` on main. The engine workflow compiles every part from source (a tag never
   reuses a cache or an earlier release), tests the standalone version on every system, writes `SHA256SUMS.txt`,
   attests every file with `actions/attest-build-provenance`, and makes the release.
3. Check one download: `gh attestation verify <file> --repo deucebucket/modot --signer-workflow
   deucebucket/modot/.github/workflows/engine.yml --source-ref refs/tags/vX.Y.Z --deny-self-hosted-runners`.

## The installers' list of releases from before attestations

`install.sh` and `install.ps1` carry `LEGACY` / `$Legacy`: each release made before releases were attested (now only
v0.5.0), with the SHA-256 of each standalone archive. Such a release installs only with exactly that digest; every
other one must pass `gh attestation verify` when gh is present.

**The release after the first attested one removes that list**, in a pull request of its own, before its tag:
from then on, the latest release and the one before it are both attested, and nothing older is needed. Removing a
line means that version can no longer be installed with the installers, only by hand.

## Moving to a new Godot version

CI downloads the official Godot zips and checks each against a pinned SHA-512. The version and the pins are in one
place, `tools/download_godot.py`. When the version moves, change `VERSION` there and every digest in `PINS`, taking
them from `SHA512-SUMS.txt` of the new release
(`https://github.com/godotengine/godot/releases/download/<version>/SHA512-SUMS.txt`), in the same pull request as
the bump. A wrong pin fails the job with a message saying so.

## After merging a change to the engine

A pull request can only read the compile cache of its own branch and of main, and engine.yml doesn't run on main on
its own: it runs for a tag, or when started by hand. So **after a pull request that changes what the engine is built
from** (`engine/build.sh`, `engine/cut.sh`, `engine/no-editor.patch`, `engine/common.txt` or a part's `.txt` list) is
merged, start the engine workflow by hand on main, once:

    gh workflow run engine.yml --ref main

That compiles the changed parts on every system and keeps them in main's cache. Every later pull request then takes
them from there instead of compiling them again, and the tests on the trimmed Godot get the new engines from that run.
Write in the merge report that it was started, with the run's number.
