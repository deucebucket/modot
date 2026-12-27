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
| `profile` | Plays like `play` and measures frame times, draw calls, memory and node counts |
| `check` | Loads every script and scene and lists what is broken |
| `import` | Imports new art and sound now, and says which files failed |
| `test` | Runs the game's own tests, and never hangs on a stuck one |
| `doc` | Looks up Godot's classes, methods and properties, offline |
| `new`, `edit`, `project` | Makes projects, and changes scenes, resources, settings and controls with Godot's own checks |
| `move`, `uses`, `unused`, `import` | Moves files without breaking what points at them, and changes how art is imported |
| `build` | Packages the finished game for Linux, Windows and macOS, and (`--web`) for the browser, with the project's own icon and version, and checks that it starts |
| `serve` | Serves a web build on this computer with the headers browsers need |
| `export` | A release build of the project's own export preset, with Godot's export templates |

The game keeps running but stays frozen between commands, so an agent never loses its place. Time
moves in exact 60 Hz ticks and drawing happens only on request, so play runs as fast as the CPU allows. Script
errors come back with the command that caused them, with file and line. New art and sound are imported
automatically, a game with broken scripts is refused instead of half started, and several games can
run at once.

**Contents:** [Install](#install) · [First run](#first-run) · [Set up your agent](#set-up-your-agent) ·
[Your own game](#your-own-game) · [Limits](#limits) · [Help](#help)

## Install

There are two versions with the same commands. Pick one.

| | Standalone | Add-on |
| --- | --- | --- |
| For | An agent, a server, or a machine without Godot | A computer where you use Godot yourself |
| Needs | Nothing else | Python 3.11 or newer, and Godot 4 |
| Runs games with | Its own trimmed Godot 4.8. No editor, nothing to operate by hand | Your Godot |
| Games | 2D drawn with OpenGL, and 3D | 2D and 3D |

### Standalone

One line installs it, and the same line again updates it to the latest release. On a bare Linux (a container, a new server), first `apt install curl ca-certificates`. Linux and macOS:

```sh
curl -fsSL https://raw.githubusercontent.com/deucebucket/modot/main/install.sh | sh
```

Windows, in PowerShell:

```powershell
irm https://raw.githubusercontent.com/deucebucket/modot/main/install.ps1 | iex
```

The safer way is two steps: download the script, read it, then run it.

```sh
curl -fsSLO https://raw.githubusercontent.com/deucebucket/modot/main/install.sh   # read install.sh, then:
sh install.sh
```

```powershell
irm https://raw.githubusercontent.com/deucebucket/modot/main/install.ps1 -OutFile install.ps1   # read it, then:
powershell -ExecutionPolicy Bypass -File install.ps1
```

What it checks, and says on its last line (`Checked: …`):

- always, that the download matches the release's `SHA256SUMS.txt`. That proves it arrived whole, not who made it:
  the sums come from the same release.
- it finds the latest release's tag first (through gh, or where github.com/deucebucket/modot/releases/latest leads),
  and downloads only that release. No tag, no install.
- releases from before attestations (only 0.5.0) install only when the download has the exact digest written in the
  script itself, with gh or without.
- every other release, with the [GitHub CLI](https://cli.github.com) installed and signed in, must pass
  `gh attestation verify`: this repository's release workflow built that very file for that release's tag, on
  GitHub's own runners. Without gh it says plainly: "checksum only; install gh to check who made it".
- an older version than the one installed is refused. To go back on purpose: `curl … | sh -s -- --allow-older`.

Anything that doesn't hold leaves the old version as it was. Everything in the script is in one function called on
its last line, so a download that breaks off runs nothing. It goes into `~/.local/share` with a link in
`~/.local/bin` on Linux and macOS, and into `%LOCALAPPDATA%` on Windows, put on your `PATH`.

By hand instead: download the file for your system from the [latest release](https://github.com/deucebucket/modot/releases/latest):

| System | File |
| --- | --- |
| Linux, x86_64 | `modot-standalone-linux-x86_64.tar.gz` |
| Linux, ARM | `modot-standalone-linux-arm64.tar.gz` |
| Windows, x86_64 | `modot-standalone-windows-x86_64.zip` |
| macOS, Apple chips | `modot-standalone-macos-arm64.tar.gz` |

Unpack it anywhere and put that folder on your `PATH`.

Linux needs glibc 2.35 or newer (Ubuntu 22.04, Debian 12, Fedora 36). If `modot` isn't
found afterwards, which is usual on macOS, add `export PATH="$HOME/.local/bin:$PATH"` to `~/.zshrc` or `~/.bashrc`.

The programs aren't signed. Windows may ask before running them. If you download with a browser on macOS,
run `xattr -dr com.apple.quarantine <folder>` once.
[What was cut from Godot](engine/README.md), and how to build it yourself.

### Add-on

**1. Godot.** Get it from [godotengine.org](https://godotengine.org/download) or your package
manager. Every change is tested with the standard build of Godot 4.8 on Linux (x86_64 and ARM), macOS
and Windows. Other versions may work, and the .NET build is untested. modot uses the first it finds:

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

### Optional: pictures and video

 `look` and `film` need somewhere to draw.

| System | What to do |
| --- | --- |
| Linux | Install Xvfb and two libraries Godot opens to draw: `apt install xvfb libxcursor1 libxi6`, `dnf install xorg-x11-server-Xvfb libXcursor libXi` or `pacman -S xorg-server-xvfb libxcursor libxi`. modot then draws invisibly, even on a server with no screen. A desktop has the libraries already; on a bare system (a container, a server), a game that can't start names the package that is missing |
| macOS, Windows | Nothing to install. Start games with `modot start --draw window`, which opens a real window. To make that the default, set the `MODOT_DRAW` environment variable to `window` |

For `.mp4` files, also install [ffmpeg](https://ffmpeg.org/download.html). Without it, `film`
still makes its sheet of stills.

### Check it

This should print a version, which of the two versions of modot it is, and which Godot it plays games with:
for example `modot 0.5.0, standalone, with its own Godot 4.8.stable.custom_build.6b1d9928d` (the version is the latest release's). If the command isn't found, open a new terminal and check that your `PATH` includes
the folder modot is in. `pipx ensurepath` and `uv tool update-shell` do that for those two.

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

- Standalone modot draws 2D games with OpenGL (Godot's Compatibility renderer) only, so a 2D game set to Forward+
  or Mobile looks different, and its answers say so. 3D games get their own renderer; on macOS, Forward+ and Mobile
  need MoltenVK or another Vulkan loader, otherwise OpenGL, named in the answer. For every renderer, use the
  add-on, or point `MODOT_GODOT` at a full Godot.
- modot never opens an editor. An agent writes the game's files; modot runs, shows, tests,
  balances and packages them.
- `build` covers games for desktop, and with `--web` for the browser (the single-threaded player, so any web server works; `modot serve` is one that also sets the headers the threaded one needs). For phones, icons and signing, use `modot export` with a preset and Godot's export templates.
- Invisible drawing uses OpenGL in software. Forward+ and Mobile games can look different from what
  players see, and 3D is slow. `--draw window` uses the real renderer and graphics card.
- `look` finds nodes by itself. Things a game draws in code need [marks](docs/fitting-a-game.md#marks).
- Models in formats Godot can't import (`.stl`, `.3mf`, USD, `.vox` and more) and models written as scripts need
  [sculta](https://github.com/wrong-nebula/sculta), a separate program; without it they are listed as `needs_sculta`.
  Models are converted on their own only on Linux with bwrap, which keeps sculta to the project; elsewhere
  `modot import --trust-models` converts them.
  `.blend` files need Blender, as in Godot. STEP files can't be read.
- No sound is played aloud or recorded. `play`, `do` and `eval` list each sound that played, with its bus and
  volume, and say when nobody could hear it.
- `try` changes values in JSON files only, not scripts or scenes.
- A bot is only as good as you write it, and can't tell you whether a game is fun.
- modot runs the game's code on your machine, like pressing Play. Only use it on projects you trust.
- On real desktops, modot is used every day on Linux. macOS and Windows pass every test on GitHub's machines, but how the download and packaged games open there (warnings, signing) is only known from people who try it: [tell us how it went](https://github.com/deucebucket/modot/issues/new?template=platform-report.yml), works or not.

## Help

- [Making a game](docs/making.md): projects, scenes, resources, settings and files
- [Command reference](docs/reference.md): every option, the output format and exit codes
- [Fitting a game](docs/fitting-a-game.md): state, bots, seeds and tests
- [What changed in each version](CHANGELOG.md), and [what is planned](https://github.com/deucebucket/modot/milestones)
- [Troubleshooting](docs/reference.md#troubleshooting)
- [Report a problem](https://github.com/deucebucket/modot/issues)

To work on modot itself, see [AGENTS.md](AGENTS.md), which is for people too.

MIT licensed. Not affiliated with the Godot project.
