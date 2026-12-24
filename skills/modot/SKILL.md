---
name: modot
description: Play, inspect, test and balance a Godot 4 game from the command line with modot. Use when working in a folder with project.godot and you need to check that scripts load, see whether a change works in the running game, reproduce a gameplay bug, or tune difficulty and balance.
---

# modot

`modot` runs a Godot game headless and frozen, and advances it only when told to. Every command
prints one JSON object. Run it inside the project, or use `modot -p <folder> <command>`.

If `modot --version` fails, install it: https://raw.githubusercontent.com/deucebucket/modot/main/README.md

## After changing the game

```sh
modot check                                # do all scripts and scenes load?
modot start --seed 1                       # restart: a running game keeps the OLD code and data
modot play "hold right 2s, tap jump"       # act, and see what changed
modot feel Player                          # look closer at one node
```

**Always read `errors`.** Script errors during a command appear there with file and line, and the
exit code is still 0. `error` (singular, exit code 1) means the command itself failed.

## Commands

| Command | Use |
| --- | --- |
| `play "hold right+up 2s, wait 1s, tap fire"` | Inputs, in order. Names are the game's input actions; a wrong name lists the valid ones |
| `play --bot --for 1m` | Let `res://modot/bot.gd` play |
| `feel` / `feel <node>` | The game's state / one node's script variables and children |
| `do <name> [args]` | Call the game's `modot_<name>()`. A wrong name lists the valid ones |
| `try "data/x.json:id.field*=1.2" --for 3m` | Compare a data change on the same seeds. Leaves files alone |
| `curve --bots idle,bot --seeds 1,2,3,4 --show time,level` | How whole runs unfold |
| `stop` | Close the game |

`changed` in the output maps each value to `[before, after]`.

## Tuning difficulty

1. Measure first: `curve` with a weak, an average and a good bot.
2. Test one idea at a time with `try`. Trust it when `seeds_up` and `seeds_down` clearly lean one way.
3. Edit the real file, then confirm with `curve` on seeds you did not tune on.
4. `curve` averages only runs still going, so read it next to `still_playing`.

Bots measure pressure and pacing, not fun. Say so, and ask a person to play it.

## If something is missing

- `feel` shows only a scene tree, or there are no bots: the game hasn't been fitted yet. Follow
  https://raw.githubusercontent.com/deucebucket/modot/main/docs/fitting-a-game.md
- The same seed gives different results: the game uses unseeded randomness. Same guide, "Seeds".
- Assets fail to load: run `godot --headless --path <project> --import` once.
- modot cannot take screenshots. Don't claim to have seen the game.
- All options: https://raw.githubusercontent.com/deucebucket/modot/main/docs/reference.md
