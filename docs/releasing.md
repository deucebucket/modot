# Making a release

1. The version goes in `modot/__init__.py` (pyproject.toml reads it from there), and `CHANGELOG.md` gets its section,
   in one pull request.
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
