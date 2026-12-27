# Changes not yet released

Each pull request that changes what modot does adds one file here, named after its number: `changelog.d/123.md`.
It holds the lines as they will read in [CHANGELOG.md](../CHANGELOG.md), usually one bullet:

```markdown
- **Short name of the change:** what is different for someone using modot, and where to read more.
```

Open the pull request first to know its number, then add the file. Two pull requests then never change the same
lines, so they don't conflict over the changelog. A release gathers the files into CHANGELOG.md with
`python3 tools/gather_changelog.py X.Y.Z` (see [docs/releasing.md](../docs/releasing.md)).
