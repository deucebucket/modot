# Working on modot

For using modot on a game, read [skills/modot/SKILL.md](skills/modot/SKILL.md) instead.

| File | Role |
| --- | --- |
| `modot/cli.py` | Commands, the move language, and diffs |
| `modot/session.py` | Starts a game, finds it again, talks to it, reads its errors |
| `modot/ready.py` | Imports new art and refuses broken scripts before a game starts |
| `modot/tests_of_game.py` | `test`: runs the game's own tests |
| `modot/make.py`, `modot/hand.gd` | `new`, `edit` and `project`: reads the steps, and carries them out inside Godot |
| `modot/doc.py`, `tools/make_docs.py` | `doc`, and what packs Godot's class reference into `godot_docs.json.xz`. Run it again for a new Godot |
| `modot/filing.py` | `move`, `uses`, `unused` and `import` |
| `modot/package.py` | `build`: packages the finished game |
| `modot/platform.py` | Everything that differs between systems: programs, folders, displays |
| `modot/eye.gd` | Takes pictures and works out where things are in them |
| `modot/trial.py` | `try` and `curve`: many runs at once |
| `modot/harness.gd` | Runs inside the game as its main loop: freezing, input, state |
| `engine/` | How the trimmed Godot and standalone modot are built. See [engine/README.md](engine/README.md) |
| `tests/game` | A tiny game where the right answers are known |

Run the tests from the repo root. They need Godot, and take under a minute:

```sh
python3 -m unittest discover tests
```

- Standard library only, Python 3.11+. No Godot plugin: the harness must work on an unmodified project.
- Every command prints one JSON object. Errors should say what to do next, or list valid names.
- The same seed must give the same result. Keep real time and real input devices out of the game.
- It must work on Linux, macOS and Windows. Keep differences in `platform.py`, and don't assume a
  desktop, a package manager or an agent. GitHub runs the tests on all three, once a pull request is ready.
- Picture tests are skipped where nothing can draw. Set `MODOT_TEST_DRAW` to `window` to run them there.
- Fix bugs with a test in `tests/test_modot.py` that fails first.
- When a command changes, update `docs/reference.md`, `skills/modot/SKILL.md` and `llms.txt`.
- Don't edit CHANGELOG.md: add `changelog.d/<number of the pull request>.md` with the lines for it, so pull requests
  don't conflict over it. A release gathers them ([changelog.d/README.md](changelog.d/README.md)).

## Pull requests

Run the tests on your own computer before you push. GitHub's time is limited and shared:

- While a pull request is worked on, GitHub tests on Linux only, and only when code or tests changed. A
  change to the engine's build (engine/, but not its notes) builds Linux x86_64 only. Docs and pictures alone
  start nothing; Python and GDScript changes never build the engine.
- When it is ready to merge, add the label `ready`. Then every system is tested once, and an engine change
  is built for every system. A push after that runs every system again, so push the last fix first. Only a
  push that changes text alone (Markdown, docs/), on code a passed run tested, runs nothing heavy
  (tools/ci_changes.py says why in the run's summary).
- A newer push stops the older run. Don't rerun a failed run to see it turn green: read the log
  (`gh run view --log-failed`) and fix the cause.
- To see how a run went, look once when it should be done, rather than polling.
