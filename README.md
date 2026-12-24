# modot

**Godot, worn by an AI agent instead of driven by one.**

Most Godot tools for agents expose the editor's buttons. modot gives an agent a few verbs that
each do a whole job and report back what happened, as one line of JSON.

| Verb | What it does |
| --- | --- |
| `play` | Advances the game with inputs or a bot, then reports what changed |
| `feel` | Reads the game's state, or any node's |
| `try` | Tests a data change against the same seeds, side by side, without touching the project |
| `curve` | Plays many runs with different bots and shows how they unfold over time |
| `do` | Calls an action the game offers |
| `check` | Loads every script and scene and lists what is broken |

The game keeps running but stays frozen between commands, so an agent never loses its place. Time
moves in exact 60 Hz ticks and nothing is drawn, so play runs as fast as the CPU allows. Script
errors come back with the command that caused them, with file and line.

**Contents:** [Install](#install) · [First run](#first-run) · [Set up your agent](#set-up-your-agent) ·
[Your own game](#your-own-game) · [Limits](#limits) · [Help](#help)

## Install

You need **Linux**, **Python 3.11 or newer** and **Godot 4**. modot is developed on Godot 4.8 and
Ubuntu 24.04; other versions are untested. There is nothing else to install, and no compiling.

**1. Godot.** Skip this if `godot --version` already prints 4.x. This is the standard x86_64 build;
for ARM or a newer version see [godotengine.org](https://godotengine.org/download/linux/).

```sh
mkdir -p ~/.local/share/modot/godot && cd ~/.local/share/modot/godot
curl -LO https://github.com/godotengine/godot/releases/download/4.8-stable/Godot_v4.8-stable_linux.x86_64.zip
unzip Godot_v4.8-stable_linux.x86_64.zip && rm Godot_v4.8-stable_linux.x86_64.zip
```

modot uses the first of these it finds: `$MODOT_GODOT`, `godot` or `godot4` on `PATH`, then
`~/.local/share/modot/godot/Godot_v4*`.

**2. modot.** Pick one:

```sh
pipx install git+https://github.com/deucebucket/modot       # with pipx
uv tool install git+https://github.com/deucebucket/modot    # with uv
```

```sh
# With neither: run it from a checkout
git clone https://github.com/deucebucket/modot ~/modot
mkdir -p ~/.local/bin && ln -s ~/modot/bin/modot ~/.local/bin/modot
```

**3. Check it.** This should print a version. If the command isn't found, add `~/.local/bin` to
your `PATH`.

```sh
modot --version
```

## First run

The repo includes a tiny game where you walk right to a goal:

```console
$ git clone https://github.com/deucebucket/modot && cd modot/tests/game
$ modot check
{"broken": [], "checked": 3, "ok": true}
$ modot start --seed 7
{"started": "/.../modot/tests/game", "state": {"steps": 0, "x": 0.0}}
$ modot play "hold right 1s, wait 1s"
{"over": false, "seconds": 2.0, "tick_ms": {...}, "ticks": 120, "changed": {"steps": [0, 120], "x": [0.0, 120.0]}}
$ modot try "data/things.json:walker.speed*=1.5" --for 1s --seeds 1,2
{"tried": ["data/things.json:walker.speed 2 -> 3.0"], ..., "metrics": {"x": {"before": 120.0, "after": 180.0, ...}}, ...}
$ modot stop
{"stopped": true}
```

## Set up your agent

modot is an ordinary command, so any agent that can run a shell can use it. It is not an MCP
server. The agent only needs to know it exists, and one file teaches it that:
[skills/modot/SKILL.md](skills/modot/SKILL.md).

**Claude Code**, for every project on this machine:

```sh
mkdir -p ~/.claude/skills/modot
curl -fL https://raw.githubusercontent.com/deucebucket/modot/main/skills/modot/SKILL.md -o ~/.claude/skills/modot/SKILL.md
```

Start a new session, then ask it to test your game, or type `/modot`. For one project only, use
`.claude/skills/modot/` inside that project instead.

**Any other agent**: add this to the file it reads for instructions, such as `AGENTS.md`:

```markdown
This is a Godot game. Test it with the `modot` command, which prints JSON. Before first use, read
https://raw.githubusercontent.com/deucebucket/modot/main/skills/modot/SKILL.md
After changing scripts or scenes run `modot check`, then `modot start --seed 1` and `modot play`.
```

**Or have the agent do it all.** Paste this:

> Install modot by following https://raw.githubusercontent.com/deucebucket/modot/main/README.md,
> set it up for yourself, then read its SKILL.md and run `modot check` on my Godot project.

An agent looking for a map of these docs can start at [llms.txt](llms.txt).

## Your own game

`check`, `play` with inputs and `feel <node>` work on a game as it is. `cd` into the folder with
`project.godot`, or pass `-p <folder>`. For useful reports, bots and fair comparisons, add a few
short functions to the game: see [Fitting a game](docs/fitting-a-game.md).

## Limits

- **No screenshots yet.** Godot's headless mode does not draw. A `look` verb is planned.
- `try` changes values in JSON files only, not scripts or scenes.
- Linux only: modot uses `/proc` to keep track of the running game.
- A bot is only as good as you write it, and can't tell you whether a game is fun.
- modot runs the game's code on your machine, like pressing Play. Only use it on projects you trust.

## Help

- [Command reference](docs/reference.md): every option, the output format and exit codes
- [Fitting a game](docs/fitting-a-game.md): state, bots and seeds
- [Troubleshooting](docs/reference.md#troubleshooting)
- [Report a problem](https://github.com/deucebucket/modot/issues)

To work on modot itself, see [AGENTS.md](AGENTS.md), which is for people too.

MIT licensed. Not affiliated with the Godot project.
