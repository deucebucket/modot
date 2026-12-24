# modot

**Godot, worn by an AI agent instead of driven by one.**

Most Godot tools for agents expose the editor's buttons. modot gives an agent a few verbs that
each do a whole job and report back what happened, as one line of JSON.

| Verb | What it does |
| --- | --- |
| `play` | Advances the game with inputs or a bot, then reports what changed |
| `feel` | Reads the game's state, or any node's |
| `look` | Takes a screenshot of this exact moment, and lists what is where |
| `film` | Plays while recording a video, plus one sheet of stills an agent can read |
| `try` | Tests a data change against the same seeds, side by side, without touching the project |
| `curve` | Plays many runs with different bots and shows how they unfold over time |
| `do` | Calls an action the game offers |
| `check` | Loads every script and scene and lists what is broken |
| `test` | Runs the game's own tests, and never hangs on a stuck one |
| `build` | Packages the finished game for Linux, Windows and macOS, and checks that it starts |

The game keeps running but stays frozen between commands, so an agent never loses its place. Time
moves in exact 60 Hz ticks and drawing happens only on request, so play runs as fast as the CPU allows. Script
errors come back with the command that caused them, with file and line. New art and sound are imported
automatically, a game with broken scripts is refused instead of half started, and several games can
run at once.

**Contents:** [Install](#install) · [First run](#first-run) · [Set up your agent](#set-up-your-agent) ·
[Your own game](#your-own-game) · [Limits](#limits) · [Help](#help)

## Install

You need **Python 3.11 or newer** and **Godot 4**. There is nothing to compile. Every change is
tested with Godot 4.8 on Linux (x86_64 and ARM), macOS and Windows; other versions may work.

**1. Godot.** Get it from [godotengine.org](https://godotengine.org/download) or your package
manager. The tests use the standard build; the .NET build is untested. modot uses the first
it finds:

1. the program named in the `MODOT_GODOT` environment variable
2. `godot` or `godot4` on your `PATH`
3. on macOS, `Godot.app` in `/Applications` or `~/Applications`
4. a file named `Godot_v4...`, as downloaded and unzipped, in:
   - Linux: `~/.local/share/modot/godot/`
   - macOS: `~/Library/Application Support/modot/godot/`
   - Windows: `%LOCALAPPDATA%\modot\godot\`

**2. modot.** Use whichever you have. All of these work on every system:

```sh
pipx install git+https://github.com/deucebucket/modot
uv tool install git+https://github.com/deucebucket/modot
python -m pip install git+https://github.com/deucebucket/modot    # inside a virtual environment
```

**3. Optional: pictures and video.** `look` and `film` need somewhere to draw.

| System | What to do |
| --- | --- |
| Linux | Install Xvfb (`apt install xvfb`, `dnf install xorg-x11-server-Xvfb` or `pacman -S xorg-server-xvfb`). modot then draws invisibly, even on a server with no screen |
| macOS, Windows | Nothing to install. Start games with `modot start --draw window`, which opens a real window. To make that the default, set the `MODOT_DRAW` environment variable to `window` |

For `.mp4` files, also install [ffmpeg](https://ffmpeg.org/download.html). Without it, `film`
still makes its sheet of stills.

**4. Check it.** This should print a version. If the command isn't found, run `pipx ensurepath` or
`uv tool update-shell`, then open a new terminal.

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
$ modot look                     # needs step 3 of the install
{"size": [1152, 648], "drawn_by": "...", "seen": [{"name": "Body", "type": "ColorRect", "rect": [120, 100, 40, 40]}], "image": "/.../look-....png"}
$ modot try "data/things.json:walker.speed*=1.5" --for 1s --seeds 1,2
{"tried": ["data/things.json:walker.speed 2 -> 3.0"], ..., "metrics": {"x": {"before": 120.0, "after": 180.0, ...}}, ...}
$ modot stop
{"stopped": true}
```

## Set up your agent

modot is an ordinary command, so any agent that can run a shell can use it. It is not an MCP
server. The agent only needs to know it exists, and one file teaches it that:
[skills/modot/SKILL.md](skills/modot/SKILL.md).

It is a standard `SKILL.md`, so put it wherever your agent keeps skills.

**Claude Code**, for every project on this machine (macOS and Linux; on Windows, save the same file
to `%USERPROFILE%\.claude\skills\modot\`):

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

- It needs Godot, but never opens the editor. An agent writes the game's files; modot runs, shows, tests,
  balances and packages them.
- `build` covers 2D games for desktop. For 3D, web, phones, icons and signing, use Godot's own export.
- Invisible drawing uses OpenGL in software. Forward+ and Mobile games can look different from what
  players see, and 3D is slow. `--draw window` uses the real renderer and graphics card.
- `look` finds nodes by itself. Things a game draws in code need [marks](docs/fitting-a-game.md#marks).
- No sound is played or recorded.
- `try` changes values in JSON files only, not scripts or scenes.
- A bot is only as good as you write it, and can't tell you whether a game is fun.
- modot runs the game's code on your machine, like pressing Play. Only use it on projects you trust.

## Help

- [Command reference](docs/reference.md): every option, the output format and exit codes
- [Fitting a game](docs/fitting-a-game.md): state, bots, seeds and tests
- [Troubleshooting](docs/reference.md#troubleshooting)
- [Report a problem](https://github.com/deucebucket/modot/issues)

To work on modot itself, see [AGENTS.md](AGENTS.md), which is for people too.

MIT licensed. Not affiliated with the Godot project.
