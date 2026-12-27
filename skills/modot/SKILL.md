---
name: modot
description: Make, play, inspect, test, balance and package a Godot 4 game from the command line with modot, without Godot's editor. Use when asked to make a Godot game, or when working in a folder with project.godot and you need to change scenes, resources or settings, check that scripts load, see whether a change works in the running game, reproduce a gameplay bug, see how it looks or where things are on screen, or tune difficulty and balance.
---

# modot

`modot` runs a Godot game headless and frozen, and advances it only when told to. Every command
prints one JSON object. Run it inside the project, or use `modot -p <folder> <command>`.

If `modot --version` fails, install it: https://raw.githubusercontent.com/deucebucket/modot/main/README.md
(standalone: `curl -fsSL https://raw.githubusercontent.com/deucebucket/modot/main/install.sh | sh`; run it again to update).

## After changing the game

```sh
modot check                                # do all scripts and scenes load?
modot import                               # import new art now; `failed` lists what Godot could not use
                                           # with sculta: .sculta scripts and .stl/.3mf/USD models become .glb first
modot start --seed 1                       # restart: a running game keeps the OLD code and data
                                           # refused if a script the scene loads is broken; see `broken`
modot play "hold right 2s, tap jump"       # act, and see what changed
modot feel Player                          # values of one node
modot look --marks                         # see it: open the PNG at `image`
```

**Always read `errors`.** Script errors during a command appear there with file and line, and the
exit code is still 0. `error` (singular, exit code 1) means the command itself failed.

## Commands

| Command | Use |
| --- | --- |
| `play "hold right+up 2s, wait 1s, tap fire"` | Inputs, in order. Names are the game's input actions; a wrong name lists the valid ones |
| `play "hold key:w 1s, turn 300 0 500ms, click Start, type \"Ann\""` | Keys, mouse look, clicks on a pixel or a node, typed text |
| `play "key ctrl+s, hold right@0.5 1s, touch Menu, swipe 100 300 to 300 300"` | Key combinations, half a stick, a finger |
| `play "hold right 9s" --until '$Player.hp < 5'` | Stop as soon as something is true (needs `start --allow-eval`) |
| `play --bot --for 1m` | Let `res://modot/bot.gd` play |
| `profile "hold key:w 5s"` | Play and measure: frame times, draw calls, memory, node counts, leaks |
| `feel` / `feel <node>` | The game's state / one node's script variables and children |
| `look [node] [--marks [names]] [--from x,y,z] [--at node]` | Screenshot of this moment, plus `seen`: every known thing with its pixel `rect`, in the pixels clicks use. `--marks Player,enemies` boxes only those names, groups or classes. In 3D, `--from` moves the camera for this picture only |
| `start --user-data saves/`, `start --keep-user-data` | Each start and each test has a fresh, empty user://. These start from a copy of a folder, or use the project's real one |
| `start --end-with-parent`, `start --max-time 5m` | From scripts and test runs: the game ends with them, or after that long, instead of running on |
| `start --allow-eval`, then `eval '$Player.hp'`, `eval '$Player.hp = 1'` | Run GDScript in the running game: read, change or call anything. `tree` is the SceneTree (there is no `get_tree()`); `eval 'load("res://tools/gen.gd").new().run()'` runs a tool script that makes art or sound. Off unless the game was started with `--allow-eval` or `MODOT_ALLOW_EVAL=1` is set. It is code execution with the user's rights: it can read and write files anywhere the user can |
| `debug "<moves>" --allow-eval` | A new game that stops at the first script error: call stack and every variable. `--at player.gd:12` stops at a line |
| `debug "<moves>" --allow-eval --slowest` | Which script functions take the time |
| `look --quiet`, `film ... --quiet` | Only the files made, and warnings: keeps your context small when the picture is all you need |
| `film "<moves>"` or `film --bot --for 5s` | Play while recording. Open `sheet`, an image of stills; `video` is for people |
| `doc Timer.start`, `doc rounded corners` | Godot 4.8's class reference. Look things up instead of guessing |
| `do <name> [args]` | Call the game's `modot_<name>()`, on the `modot` group's node or else the scene's root. A wrong name lists the valid ones |
| `sounds` in an answer | What played: `stream`, `bus`, `volume_db`, `looped`. `silent` or `loud` is a bug to look at; `check` lists `quiet_sounds` in scenes |
| `try "data/x.json:id.field*=1.2" --for 3m` | Compare a data change on the same seeds. Leaves files alone |
| `curve --bots idle,bot --seeds 1,2,3,4 --show time,level` | How whole runs unfold. A game that starts on a menu: add `--scene res://level.tscn` |
| `test [name]` | Run the game's own tests in `res://tests`. Headless: check what is drawn with `start`, `eval` and `look` instead. A slow test sets its own limit with a line `# modot: limit 15m`; `# modot: not a test` keeps a helper script out |
| `build [--for linux,windows,macos]` | Package the finished game. Check `starts` in the result. A download that doesn't match its checksum is refused |
| `build` (icon, version) | Uses `application/config/icon`, `version` and `description` in each build: Windows icon and version resource, macOS .icns, Linux .desktop and .png, web favicon. `warnings` says when one was not used |
| `build --web` | Browser build: `builds/<name>-web/` and a zip; needs Godot's web export template; `starts` is checked in a headless browser (`--no-check` skips); `--threads` for the threaded player |
| `serve builds/<name>-web` | Serve a web build with COOP/COEP headers (long-running) |
| `build [--for linux,windows,macos]` | Package the finished game. Takes about 2 minutes (more the first time, for the download); progress lines go to stderr, stdout stays the one JSON object. Check `starts` in the result. A download that doesn't match its checksum is refused |
| `export [preset] [--scene res://x.tscn]` | Release build of the project's own export preset (needs Godot's export templates) |
| `log [--lines 40]` | The last lines the game printed, also after it ended |
| `stop` | Close the game |

To keep several games open at once, name them: `modot --session a start`, `modot --session b start`.
Game arguments: `modot start --arg=level=2 --arg=--zoom=2` (join with `=`); the game reads them with `OS.get_cmdline_user_args()`.

`changed` in the output maps each value to `[before, after]`.

## Making and changing the game

Write scripts, shaders and JSON as text. For everything else, don't write `.tscn`, `.tres` or `project.godot` by hand:

```sh
modot new mygame                                    # a project that already runs
modot edit main.tscn                                # show the scene
modot edit main.tscn "add Sprite2D Body in Player" "set Player/Body.texture = res://a.png"
modot edit shape.tres "new CircleShape2D" "set .radius = 12"
modot edit menu.tscn "new Control Menu" "layout . full rect" "add VBoxContainer Box" "layout Box center"  # the anchor menu
modot project "action jump key:Space pad:a" "set display/window/size/viewport_width = 640"
modot move art/a.png art/hero.png                   # never mv: this fixes what points at it
```

Steps are saved all together or not at all. All of them: https://raw.githubusercontent.com/deucebucket/modot/main/docs/making.md

## Checking how it looks

1. `modot look --marks`, then **open the image file**. The JSON says where things are, but only the
   picture shows overlap, wrong colors and unreadable text.
2. Use `rect`, `cut_off` and `off_screen` for exact placement. Zoom in with `modot look <node>`.
3. For movement and animation, use a short `film` and read its `sheet`.
4. If it says the game can't draw, run `modot start --draw window` and play to that point again. With
   the same `--seed` and moves you get the same moment. On a machine with no screen, install Xvfb (and on a bare Linux what `install` in the answer names).
5. `drawn_by` names the renderer. If the game uses another one, don't judge lighting or effects from it.
6. modot draws on the graphics card with the game's own renderer when there is one; standalone modot
   too for 3D games, but always with OpenGL for 2D ones. If an answer has `not_as_players_see` or `potato`, the picture is
   not what players see: don't judge light, shadows or effects by it. `look --beside ref.png` compares
   a shot with a reference, with light numbers for both.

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
- Art looks old or is missing: run `modot start` again. It imports whatever changed.
- `look` misses enemies or bullets: they are drawn in code. Same guide, "Marks".
- All options: https://raw.githubusercontent.com/deucebucket/modot/main/docs/reference.md
