# Contributing

How the code is laid out, the rules it keeps and how its tests run are in [AGENTS.md](AGENTS.md).

- Fix a bug with a test in `tests/test_modot.py` that fails first, and run the tests on your own computer before
  you push: `python3 -m unittest discover tests`.
- When a command changes, update `docs/reference.md`, `skills/modot/SKILL.md` and `llms.txt`.
- **The changelog:** don't edit CHANGELOG.md. A pull request that changes what modot does adds its own file,
  `changelog.d/<number of the pull request>.md`, with its lines as they will read there. A release gathers them.
  See [changelog.d/README.md](changelog.d/README.md).
