# Command reference

Run modot inside a Godot project, or point it at one: `modot -p <folder> <command>`. The `-p` goes
before the command. `modot <command> --help` lists the options.

## Output

Each command prints one JSON object on one line.

| Key | Meaning |
| --- | --- |
| `error` | The command failed. Other keys may help, such as `options` or `actions` listing valid names |
| `errors` | Godot script or engine errors logged during this command, with `[res://file.gd:line]` |

| Exit code | Meaning |
| --- | --- |
| 0 | The command ran. **Still look for `errors`:** the game may have hit a script error |
| 1 | `error` is set, or `check` found something broken |
| 2 | The command line was wrong. The message is plain text on stderr |

Times are written `500ms`, `2s` or `3m`. The game advances 60 ticks per second of game time.

## start

`modot start [--seed N] [--scene res://x.tscn] [--arg ARG]`

Starts the game, or restarts it, frozen on its first tick. `--seed` reaches the game as `--seed=N`.
Repeat `--arg` for other game arguments, joined with `=`: `--arg=--meta=2`.

`play`, `feel` and `do` start the game themselves if it isn't running. **Use `start` again after
editing scripts, scenes or data**, because a running game keeps the old version.

## play

`modot play "<moves>" [--for TIME] [--bot [res://path.gd]]`

| Move | Effect |
| --- | --- |
| `hold right 2s` | Holds an input action |
| `hold right+up 2s` | Holds several |
| `tap jump`, or `jump` | Presses for 3 ticks |
| `wait 1s` | Lets time pass |

Separate moves with commas; they run in order. Names are the game's input actions. `right` also
finds `move_right` or `ui_right`. `--bot` alone uses `res://modot/bot.gd`; a bot needs `--for`.

Returns `ticks`, `seconds`, `over` (the run ended, which also stops `play` early), `tick_ms` (time
per tick on this machine, without drawing) and `changed`, which maps each changed value to
`[before, after]`.

## feel

`modot feel [node]`

Without a node: the game's own `modot_state()`, or the scene tree if it has none. With a node path
or name: its position, script variables and children. Long lists are shown as a count.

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
slice. Averages cover only runs still going, so read them next to `still_playing`.

`--jobs` is how many games run at once. The number of physical CPU cores is a good value.

## check

`modot check`

Loads every script and scene, except in `addons/`, and lists the `broken` ones. It finds code that
doesn't compile and missing files, not mistakes that only happen during play.

## stop

`modot stop`

Closes the game. It also closes itself after 15 minutes without a command.

## Troubleshooting

| Problem | Fix |
| --- | --- |
| `modot: command not found` | Add `~/.local/bin` to `PATH`, then open a new terminal |
| `Godot not found` | Install it, or `export MODOT_GODOT=/path/to/godot` |
| Textures, sounds or fonts fail to load | Import them once: `godot --headless --path <project> --import` |
| `The game did not start` | Read `errors`, then run `modot check` |
| My edit has no effect | Run `modot start` again |
| The same seed gives different results | Something uses `randf()` or the real clock. See [seeds](fitting-a-game.md#seeds) |
| `try` says there was no difference | The changed value wasn't used in that time. Play longer with `--for` |
| `still_playing` drops and averages jump | Weak runs ended, so only strong ones are being averaged |
| Everything is stuck | `modot stop`. The game's log is `$XDG_RUNTIME_DIR/modot-<uid>/<project>/game.log` |

Physical keyboards and gamepads are unbound from the game while modot plays, so they can't
interfere. Code that reads a device directly, not through input actions, can still see it.
The game listens only on localhost and needs a random token that is new each session.
