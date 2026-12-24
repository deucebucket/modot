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

The game stays running but frozen between commands, so an agent never loses its place. Time moves
in exact 60 Hz ticks and nothing is drawn, so play runs as fast as the CPU allows. Script errors
that happen during a command come back with that command, with file and line.

```console
$ modot start --seed 7
$ modot play "hold right 2s, wait 1s"
{"over": false, "seconds": 3.0, ..., "changed": {"enemies": [0, 4], "squad[0].x": [0.0, 190.0]}}
$ modot play --bot --for 1m
$ modot try "data/enemies.json:runner.speed*=1.3" --for 4m
```

## Install

Needs Linux, Python 3.11+ and Godot 4 (developed on 4.8). No other dependencies.

```sh
git clone https://github.com/deucebucket/modot
./modot/bin/modot --help        # run it from the checkout, or:
pipx install ./modot
```

modot looks for `godot` on `PATH`, or set `MODOT_GODOT` to the binary. Run it from inside a Godot
project, or pass `-p <project>`.

## Fitting a game

`play` with inputs, `feel <node>` and `check` work on a game as it is. To get the rest, add one
node to the `modot` group and give it any of these:

```gdscript
func modot_state() -> Dictionary:   # what `feel` and `play` report, and what `try` compares
	return {"phase": phase, "score": score, "hp": player.hp}

func modot_over() -> bool:          # stops `play` when the run ends
	return phase == "lost"

func modot_give_coins(n: int):      # any other modot_* method becomes `modot do give_coins 50`
	coins += n
```

`--bot` runs `res://modot/bot.gd`: a script with `act(node) -> Dictionary`, returning the input
actions to hold this tick, such as `{"move_left": true}`.

`try` starts the game with `-- --seed=N`. For fair comparisons, read that from
`OS.get_cmdline_user_args()` and use one seeded `RandomNumberGenerator` for all gameplay.

## Limits

- No screenshots yet: Godot's headless mode does not draw. An offscreen `look` verb is planned.
- `try` changes JSON data only, not scripts or scenes.
- A new project with imported art needs one `godot --headless --import` first.
- The bot is only as good as you write it. A change that helps a bot may not help a person.
- The game listens on localhost only, with a random token per session. It closes after 15 idle minutes.

## Tests

```sh
python3 -m unittest discover tests
```

MIT licensed. Not affiliated with the Godot project.
