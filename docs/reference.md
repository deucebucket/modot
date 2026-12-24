# Command reference

Run modot inside a Godot project, or point it at one: `modot -p <folder> <command>`. `modot <command> --help` lists the options.

## Output

Each command prints one JSON object on one line.

| Key | Meaning |
| --- | --- |
| `error` | The command failed. Other keys may help, such as `options` or `actions` listing valid names |
| `note` | Something worth knowing, such as that no game was running and a new one was started |
| `imported` | New or changed art, sound and named scripts that modot had Godot import first |
| `errors` | Godot script or engine errors logged during this command, with `[res://file.gd:line]` |

| Exit code | Meaning |
| --- | --- |
| 0 | The command ran. **Still look for `errors`:** the game may have hit a script error |
| 1 | `error` is set, `check` found something broken, or a `test` failed |
| 2 | The command line was wrong. The message is plain text on stderr |

Times are written `500ms`, `2s` or `3m`. The game advances 60 ticks per second of game time.

## start

`modot start [--seed N] [--scene res://x.tscn] [--draw MODE] [--renderer WHICH] [--anyway] [--arg ARG]`

Starts the game, or restarts it, frozen on its first tick. `--seed` reaches the game as `--seed=N`.
Repeat `--arg` for other game arguments, joined with `=`: `--arg=--meta=2`.

`--draw` and `--renderer` are explained under [Pictures](#pictures).

Any game already running is closed first. If a script or scene is broken, the new one is **not
started**, and `broken` lists the files.
`--anyway` starts it regardless. The check is skipped when nothing changed since it last passed.

The other commands start the game themselves if it isn't running. **Use `start` again after
editing scripts, scenes or data**, because a running game keeps the old version.

## play

`modot play "<moves>" [--for TIME] [--bot [res://path.gd]]`

Separate moves with commas; they run in order.

| Move | Effect |
| --- | --- |
| `hold right 2s`, `hold right+up 2s` | Holds one or several input actions |
| `hold right@0.5 2s` | Holds it halfway, like an analog stick |
| `tap jump`, or `jump` | Presses for 3 ticks |
| `wait 1s` | Lets time pass |
| `click Buy`, `click 400 300`, `click right Buy`, `double Item` | Moves the mouse there and clicks |
| `point 400 300` | Moves the mouse |
| `drag Card to Slot 0.5s` | Drags with the left button. The default is 20 ticks |
| `scroll down 3 on List` | Turns the wheel |
| `key Ctrl+S`, `hold key:W 1s` | Real keys. They press whatever actions the game bound to them |
| `hold pad:a 1s`, `hold stick:left_x-@0.5 1s`, `hold mouse:left 1s` | Real controller and mouse buttons |
| `type "Al, Bo"` | Types into whatever has focus |
| `touch 100 200 1s`, `swipe 100 200 to 300 200 0.3s` | A finger |

**Places** are pixels of the picture `look` takes, or the name or text of something on screen. Names are looked up when their turn
comes. If nothing by that name is visible, play stops and lists what is. Use quotes around names with spaces: `click "New game"`.

**Actions** are the game's input actions. `right` also finds `move_right`, the only action ending in `_right`, or
`ui_right`; `used` then says which it was.

`--bot` alone uses `res://modot/bot.gd`; a bot needs `--for`. `--until '$Player.position.x > 500'` stops as soon as a
condition is true, and `until` says whether it was. Conditions are written as for [eval](#eval).

Returns `ticks`, `seconds`, `over` (the run ended, which also stops `play` early), `tick_ms` (time
per tick on this machine, without drawing) and `changed`, which maps each changed value to
`[before, after]`.

In a window (`--draw window`), a game that asks where the mouse is, instead of waiting for mouse events, gets the place of the
real one. It works as expected when hidden or not drawing.

## eval

`modot eval '<GDScript>'` runs code inside the running game, and returns the last line's value, what it `printed`, and
what `changed` in the game's state.

```sh
modot eval '$Player.health'
modot eval '$Player.position = Vector2(50, 60)'
modot eval 'for e in tree.get_nodes_in_group("enemies"): e.queue_free()'
```

`$Player` and `%Name` start from the scene's first node. `game` is the node in the `modot` group, `scene` the current scene,
`tree` the SceneTree. Longer code can come from a file: `modot eval - < check.gd`. This changes only the running
game, not its files.

## debug

`modot debug "<moves>" [--at script.gd:LINE] [--stops N] [--watch EXPR] [--members]`

Plays a new game of its own and stops at the first script error, or at the lines you name. For each stop it returns why,
`called_by` (the call stack), and every local variable; `--members` adds the object's own, and `--watch "hp * 2"` works
something out there. Takes `--bot`, `--for`, `--until`, `--seed`, `--scene` and `--arg` as `play` and `start` do.

## doc

`modot doc <class, member or words> [--all]`

Looks things up in the class reference of Godot 4.8, which comes with modot. It needs no project and no network.

| Example | Gives |
| --- | --- |
| `modot doc Timer` | What it is, what it inherits, and all its properties, methods and signals. `--all` adds inherited ones |
| `modot doc Timer.start` | One member in full. Inherited ones are found too |
| `modot doc lerp`, `modot doc @export` | Global functions and annotations |
| `modot doc Timer.TimerProcessCallback` | The values of an enum |
| `modot doc rounded corners` | A search, best matches first |

In standalone modot, a `note` marks classes that its trimmed Godot leaves out.

## profile

`modot profile "<moves>" [--top 12] [--draw hidden]`

Plays a new game of its own and lists the script functions that took the most time: calls, `own_ms`, and `total_ms` with
everything they called. `before_and_after` compares nodes, orphan nodes (removed but never freed), objects, memory and,
with `--draw`, draw calls. Numbers that keep growing are leaks. Measuring slows the game, so compare functions with each
other, and use `tick_ms` from `play` for the real speed.

## feel

`modot feel [node]`

Without a node: the game's own `modot_state()`, or the scene tree if it has none. With a node path
or name: its position, script variables and children. Long lists are shown as a count.

## look

`modot look [node] [--marks] [--out FILE.png]`

Saves a picture of this exact moment and returns its path as `image`. The game doesn't advance.

| Key | Meaning |
| --- | --- |
| `size` | Width and height of the full picture |
| `seen` | What is in it: `name`, `type`, `rect` as `[x, y, width, height]`, and `text` for labels. `cut_off` means partly outside. Three or more of the same kind share one entry, with a `count` and their `rects`. With a node, only what the zoomed picture shows |
| `off_screen` | How many known things are outside the picture, and some of their names |
| `drawn_by` | The renderer and graphics device |
| `crop`, `zoom` | With a node: the part shown, and how much it was enlarged |

Positions are pixels in the full picture, from the top left. `--marks` draws a named box around
everything listed. Naming a node, by name or path, zooms in on it. `seen` covers sprites, UI,
2D hitboxes, 3D objects (their center only) and the game's own [marks](fitting-a-game.md#marks). It
reports where things are, not whether something covers them: check the picture for that.

## film

`modot film "<moves>" [--for TIME] [--bot [PATH]] [--fps 15] [--out FILE.mp4]`

Exactly like `play`, but records. Returns `video`, if ffmpeg is installed, and `sheet`: one image
with up to nine stills, read left to right and top to bottom. `sheet_seconds` gives the time of
each. Keep films short, as every picture takes time to draw.

## Pictures

`look` and `film` need a game that was started able to draw. `--draw` on `start` decides:

| Mode | What happens |
| --- | --- |
| `auto` | The default: `hidden` if possible, otherwise `off`. Never opens a window by surprise |
| `hidden` | Draws on an invisible display. Linux with Xvfb only |
| `window` | Opens a real window, on any system with a screen. Leave it open while modot works |
| `off` | Doesn't draw. The fastest, and what `try`, `curve` and `check` always use |

Set the `MODOT_DRAW` environment variable to change the default.

`--renderer` is `auto`, `project` or `compatibility`. `auto` uses the game's own renderer in a
window, and OpenGL (Godot's Compatibility renderer) when hidden, because that works without a
graphics card. For true colors, lighting and 3D effects, use `--draw window`. Standalone modot always uses OpenGL.

Pictures are saved outside the project, so Godot doesn't import them: in `~/.cache/modot` on Linux,
`~/Library/Caches/modot` on macOS and `%LOCALAPPDATA%\modot\pictures` on Windows. modot doesn't
delete them.

**Xvfb without admin rights**, on Debian or Ubuntu:

```sh
cd "$(mktemp -d)" && apt-get download xvfb
dpkg-deb -x xvfb_*.deb ~/.local/share/modot/xvfb
```

Or point `MODOT_XVFB` at the program, wherever it is.

## do

`modot do <name> [args...]`

Calls the game's `modot_<name>` method. Arguments are read as JSON where possible, so `5` is a
number. Returns `result` and the new `state`. An unknown name lists the ones that exist.

## try

`modot try "<file>.json:<path><op><value>" ... [--seeds 1,2,3] [--for 3m] [--bot PATH] [--jobs 2] [--arg ARG]`

Copies the project to a temporary folder twice, changes one copy, plays both on each seed, and
compares. Your files are not touched. Paths use dots; list entries go by their `id` or position.
The operators are `=`, `*=` and `+=`.

```sh
modot try "data/weapons.json:shotgun.damage*=1.2" "data/enemies.json:0.speed+=5"
```

`metrics` holds each top-level number in the state that differed: averages `before` and `after`,
and `seeds_up` / `seeds_down`, the number of seeds where it rose or fell. If those are split, the
change is probably noise. `endings` counts how runs ended, using `phase` from the state.

## curve

`modot curve [--bots idle,bot] [--seeds 1,2,3] [--for 5m] [--slice 30s] [--show time,level] [--jobs 2] [--arg ARG]`

Plays every bot on every seed. Bot names are files in `res://modot/`, without `.gd`. For each bot:
`runs` is how each seed ended, and every metric is a list with its average at the end of each
slice. `still_playing` counts the runs that had not ended by then. A run counts toward the averages up
to the slice it ended in, so once runs drop out, only the strong ones are being averaged.

`--jobs` is how many games run at once. The number of physical CPU cores is a good value.

## check

`modot check`

Loads every script and scene, except in `addons/`, and lists the `broken` ones. It finds code that
doesn't compile and missing files, not mistakes that only happen during play.

## test

`modot test [NAME ...] [--limit 60s] [--jobs 2] [--arg ARG]`

Runs the game's own tests: scripts in `res://tests` that extend `SceneTree`. Names pick some of
them. `ok` is true when all passed, and `tests` has each result: `said`, the last line it printed, or
`output` and `errors` when it failed. A test fails if it exits with
anything but 0, logs an error, gets stuck after a script error, or passes the `--limit`. See
[writing tests](fitting-a-game.md#tests).

## new, edit, project, move, uses, unused, import

See [Making a game from the command line](making.md).

## build

`modot build [--for linux,linux-arm,windows,macos] [--out FOLDER]`

Packages the finished game for people to play. Without `--for`, it builds for this computer's system.
Results go to `builds/` in the project, or to `--out`, replacing only folders modot made: for each system, a folder and a `.zip` of it.
You don't need export presets or Godot's export templates.

| Key | Meaning |
| --- | --- |
| `program` | What the player runs |
| `zip` | The same thing, ready to send |
| `starts` | `true` if the finished game ran for 2 seconds without errors. Builds for other systems can't be tried here, and say so |

- A game with broken scripts is not built. If the finished game has errors, `ok` is false.
- The first build for a system downloads a small player (from modot's releases) and keeps it.
- Built games use Godot's Compatibility renderer (OpenGL). If yours is set to another, a `note` says so.
- `modot/`, `tests/` and `test/` are left out. JSON, text, CSV and config files are included. If the project
  has an `export_presets.cfg`, the first preset's own include and exclude filters are used as well.
- **Not covered:** 3D games, GDExtension plugins, custom icons, code signing and web or phone builds. Use
  Godot's export for those. Windows and macOS warn players about
  unsigned games, and macOS games run on Apple's own chips, not Intel Macs.

## Several games at once

Each project has one running game. Name more with `--session`, or with the
`MODOT_SESSION` environment variable:

```sh
modot --session left start --seed 1
modot --session right start --seed 2
modot --session left play "hold right 2s"
```

They share the project's files and the player's save folder. `test`, `try` and `curve` don't use
sessions, so they can always run alongside.

## stop

`modot stop`

Closes the game, or the one named by `--session`. It also closes itself after 15 minutes without a command.

## Troubleshooting

| Problem | Fix |
| --- | --- |
| `modot: command not found` | Run `pipx ensurepath` or `uv tool update-shell`, then open a new terminal |
| `This game uses 3D parts` | Standalone modot is 2D only. Install Godot and set `MODOT_GODOT` to the program |
| `Godot not found` | Install it, use standalone modot, or set the `MODOT_GODOT` environment variable to the program |
| `This needs a game that can draw` | See [Pictures](#pictures) |
| Colors or effects look wrong in pictures | They were drawn with OpenGL. Use `modot start --draw window` |
| Textures, sounds or fonts fail to load | modot imports what changed when the game starts, so run `modot start` again. To import everything again, delete the project's `.godot` folder first |
| `Not started: these files are broken` | Fix the files in `broken`; `errors` has the lines |
| `The game did not start` | Read `errors`, then run `modot check` |
| My edit has no effect | Run `modot start` again |
| The same seed gives different results | Something uses `randf()` or the real clock. See [seeds](fitting-a-game.md#seeds) |
| `try` says there was no difference | The changed value wasn't used in that time. Play longer with `--for` |
| `still_playing` drops and averages jump | Weak runs ended, so only strong ones are being averaged |
| Everything is stuck | `modot stop`. The game's log is `game.log`, under `modot-<user>` in `$XDG_RUNTIME_DIR` or the system's temporary folder |

With Godot 4.5 or newer, games run by modot don't see real controllers, so you can play something else with yours meanwhile. Real
keyboards are unbound from the game's actions; code that reads keys directly can still see one typed
into a `--draw window` game.
The game listens only on localhost and needs a random token that is new each session.
