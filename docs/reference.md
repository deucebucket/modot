# Command reference

Run modot inside a Godot project, or point it at one: `modot -p <folder> <command>`. `modot <command> --help` lists the options.

## Output

Each command prints one JSON object on one line. Wrong words do too: `error`, the command's `usage`, and a `hint`
where there is a likely fix. Only `--help` and `--version` print plain text. `--version` says which modot, `standalone` or `add-on`,
and which Godot it plays games with.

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

`modot start [--seed N] [--scene res://x.tscn] [--draw MODE] [--renderer WHICH] [--potato] [--anyway] [--allow-eval] [--end-with-parent] [--max-time 5m] [--keep-user-data | --user-data DIR] [--arg ARG]`

Starts the game, or restarts it, frozen on its first tick. `--seed` reaches the game as `--seed=N`.
Repeat `--arg` for other game arguments. They reach the game's `OS.get_cmdline_user_args()` as given.
One that starts with a dash must be joined with `=`: `--arg=--meta=2`, not `--arg --meta=2`.

`--draw`, `--renderer` and `--potato` are explained under [Pictures](#pictures).
When the game can draw, `drawing` says what draws it: `adapter`, `vendor`, `renderer`, `driver`, and
`software`, which is true when the pictures are made by the processor instead of a graphics card.

Any game already running is closed first. If a script or scene the game can load is broken, the new one is
**not started**, and `broken` lists the files. What the game can load is the scene it starts with, the autoloads,
and whatever they name by path, uid or `class_name`, and so on. Broken files the game never loads don't stop it:
the game starts, and `broken_elsewhere` lists them.
`--anyway` starts it regardless. The check is skipped when nothing changed since it last passed.

`--allow-eval` lets this game take [eval](#eval), [debug](#debug) and `play --until`, which run any GDScript they are
given, as you. They are off unless it is given, or `MODOT_ALLOW_EVAL=1` is set, which also covers the games other
commands start. When they are on, the answer says so: `"eval": "code execution is on for this session"`.

The other commands start the game themselves if it isn't running. **Use `start` again after
editing scripts, scenes or data**, because a running game keeps the old version.

Each start has a fresh, empty user:// of its own, so games side by side, and runs one after another, never see
each other's saved settings and files. `user_data` in the answer is where it is, to look at what the game saved;
it is emptied at the next start. `--keep-user-data` uses the project's real user:// folder, as the editor does.
`--user-data DIR` starts from a copy of DIR, for a game that needs saved files to begin with; DIR itself is not
changed. The games of `try` and `curve` have fresh ones too.

The game outlives the command that started it, on purpose, and runs until `modot stop`, or 15 minutes without a
command. It ends itself within a few seconds when its project folder or its session folder is deleted.
`--end-with-parent` also ends it when the program that ran `modot start` ends, such as a test run or a script;
`MODOT_END_WITH=<process number>` does the same for every game started, by any command. `--max-time 5m`, or
`MODOT_MAX_TIME` in seconds, ends it after that long. modot's own tests use both, so a test run that is broken off
leaves no game behind.

## play

`modot play "<moves>" [--for TIME] [--bot [res://path.gd]] [--until CONDITION]`

| Move | Effect |
| --- | --- |
| `hold right 2s` | Holds an input action |
| `hold right+up 2s` | Holds several |
| `hold right@0.5 2s` | Holds an action halfway, as an analog stick would. From above 0 to 1 |
| `tap jump`, or `jump` | Presses for 3 ticks |
| `wait 1s` | Lets time pass |
| `hold key:w 2s`, `tap key:space` | Holds or presses a key. Names as Godot writes them: `w`, `shift`, `escape`, `enter`, `up`, `f1` |
| `key ctrl+s`, `hold key:shift+up 1s` | A key with `shift`, `ctrl`, `alt` or `meta` (also `cmd`) held. `key x` is `tap key:x`. Letters and signs come out as on a US keyboard: `key shift+1` types `!` |
| `hold mouse:left 1s`, `tap mouse:right` | Holds or presses a mouse button |
| `turn 200 -50 1s` | Moves the mouse by 200 pixels right and 50 up, spread over 1s, as mouse look reads it. Without a time, in one tick |
| `point 300 200`, `point Menu` | Moves the mouse to a pixel, or to the middle of a node |
| `click 300 200`, `click Menu`, `click right 300 200` | Moves there and clicks. Without a place, clicks where the mouse is |
| `drag 100 100 to 300 200 1s` | Holds the left button from one pixel to another |
| `scroll down 3` | Turns the wheel, `up`, `down`, `left` or `right` |
| `type "Hello, you"` | Types text, one letter per tick, into whatever has the keyboard |
| `touch 300 200`, `touch Menu 1s` | A finger on a touch screen, for 3 ticks or as long as given |
| `swipe 100 300 to 300 300 0.5s` | A finger from one pixel to another. Without a time, over 10 ticks |

Pixels in moves are pixels of the picture `look` takes, so a place `look` lists can be clicked as it is, also when the game is drawn small and enlarged or has black bars. Without drawing, the game gets the window size it asks for, so places, clicks and drag and drop work the same.

Separate moves with commas; they run in order. Names are the game's input actions. `right` also
finds `move_right`, the only action ending in `_right`, or `ui_right`; `used` then says which it was. `--bot` alone uses `res://modot/bot.gd`; a bot needs `--for`.
When nothing is in the `modot` group, as on a menu, the bot holds nothing and waits: `bot_waited` counts those ticks
and `bot_note` says how to start in the level ([Games that start on a menu](fitting-a-game.md#games-that-start-on-a-menu)).

Keys and mouse buttons press the actions they are bound to, as they would for a player, and reach the
game's own `_input` as real events. Pixels are those of `look`'s pictures. Mixing them is fine:
`hold key:w+mouse:left 2s` walks and fires. They come from a device of modot's own, so a person using the same
computer can't press the game's actions. A finger also clicks with the left button, as on a phone, unless the game
turned `input_devices/pointing/emulate_mouse_from_touch` off. Without drawing (`--draw off`), Godot can't capture the
mouse, so `Input.mouse_mode` stays visible: if mouse look only turns while the mouse is captured,
start with `--draw hidden`.

`--until '$Player.position.x > 500'` stops as soon as the condition is true, checked before every tick and after the
last, and `until` says whether it came true. It is written as for [eval](#eval), as one value, without `await`,
and like eval it needs `start --allow-eval` or `MODOT_ALLOW_EVAL=1`.
With `--until` but no moves and no `--for`, play goes on for at most 1m.

Returns `ticks`, `seconds`, `over` (the run ended, which also stops `play` early), `tick_ms` (time
per tick on this machine, without drawing) and `changed`, which maps each changed value to
`[before, after]`.

### Sounds

`play`, `film`, `profile`, `do` and `eval` list in `sounds` each sound that played while they ran:

| Key | Meaning |
| --- | --- |
| `stream` | The sound's file, or its class when it was made in code |
| `node`, `bus`, `volume_db` | The player (the first one, when several played the same sound), its bus and its own volume |
| `looped` | The stream loops, as music should and a one-shot shouldn't |
| `tick`, `already`, `times` | The tick of `play` it was first heard at (a sound shorter than a tick: the tick it ended at), or `already` when it was playing before the command began, and how often it started |
| `silent` | Why nobody hears it: a volume of -60 dB or less, alone or after its buses, or a muted bus |
| `loud` | Above 0 dB after its buses, where it can clip |

The sound itself isn't played aloud or recorded, and the distance of a 2D or 3D player to the listener isn't counted.
A player whose bus doesn't exist plays on Master and shows `Master`: `check` finds those in scenes, as `no_bus`.

## eval

`modot eval '<GDScript>' [--limit TIME]`

Runs code inside the running game, and returns the value of its last line as `value`, what it `printed`, and what
`changed` in the game's state. The game stays paused.

**eval is code execution in the game, with your rights.** The code can do anything you can: read and write files anywhere you can, delete them, run programs, use the network. So the game must be started with it on: `modot start --allow-eval`, or `MODOT_ALLOW_EVAL=1`.
Otherwise the game refuses it.

```sh
modot eval '$Player.health'
modot eval '$Player.position = Vector2(50, 60)'
modot eval 'for enemy in tree.get_nodes_in_group("enemies"): enemy.queue_free()'
modot eval - < check.gd
```

The code is the body of a function. `$Player`, `$"Name with spaces"` and `%Unique` start from the scene's first
node, as in a script on it. `game` is the node in the `modot` group, `scene` the current scene, `root` the window
and `tree` the SceneTree. The code is not in a node, so `get_tree()` and `get_node()` don't exist there: use `tree`,
`root`, `scene` and `$Name`, and `hint` says so when they are tried. Tabs or spaces both work. A last line without a
value, such as a loop or a call that returns nothing, gives `null`. `-` reads the code from standard input.

Godot's complaints about the code, whether it doesn't compile or fails while running, come back in `errors`. After
`tree.change_scene_to_file(...)` the answer waits for the new scene, so `state` already shows it.

To run a tool script of the project's own, such as one that draws art or writes sounds, load it and call it:
`modot eval 'load("res://tools/gen.gd").new().run()'`. See [Art and sound from code](making.md#art-and-sound-from-code).

Code may `await`. It waits in game time, at most `--limit` (default 10s), and is then stopped with an `error`.
Code that never lets go of the game, such as `while true: pass`, can't be stopped from inside it: 5 seconds of real
time after `--limit`, modot ends the game and says so in `error`. Start it again with `modot start --allow-eval`.
Values that JSON can't hold come out as text: `"inf"`, `"nan"`, and `"a freed object"`.

## debug

`modot debug "<moves>" [--allow-eval] [--at script.gd:LINE] [--errors] [--stops N] [--watch EXPR] [--members] [--slowest [N]]`

Plays a new game of its own under Godot's debugger, and leaves the running one alone. It stops at the first script
error, or, with `--at`, only at those lines (add `--errors` to stop at errors too). `--at` takes a path from the
project folder, `./player.gd`, `res://player.gd` or a full path, and can be repeated. Godot's debugger runs any
code it is given, so `debug` needs `--allow-eval` or `MODOT_ALLOW_EVAL=1`, as eval does.

Each of `stops` has `at`, `why`, `called_by` (the call stack) and `locals`, every local variable. `--members` adds
the object's own variables, and `--watch "hp * 2"` works something out there; both can be repeated. `--stops 3`
reports the first three stops. If it never stopped, `note` says so.

`--slowest` doesn't stop: it plays with Godot's script profiler on, and lists the 12 (or N) script functions that
took the most time, with `calls`, `own_ms`, `total_ms` with what they called, and `own_ms_per_tick`. Measuring slows
the game, so compare functions with each other, and use `tick_ms` from `play` for the real speed.

Takes `--bot`, `--for`, `--until`, `--seed`, `--scene` and `--arg` as `play` and `start` do. Nothing draws.

## feel

`modot feel [node]`

Without a node: the game's own `modot_state()`, or the scene tree if it has none. With a node path
or name: its position, script variables and children. Long lists are shown as a count.

## look

`modot look [node] [--marks [NAMES]] [--beside PICTURE] [--from X,Y,Z] [--at X,Y,Z|NODE] [--out FILE.png] [--quiet]`

Saves a picture of this exact moment and returns its path as `image`. The game doesn't advance.
`--quiet` answers with the files only (`image`, and `beside`'s picture), plus `note`, `errors` and
the warnings that a picture isn't what players see.

| Key | Meaning |
| --- | --- |
| `size` | Width and height of the full picture |
| `seen` | What is in it: `name`, `type`, `rect` as `[x, y, width, height]`, and `text` for labels. `cut_off` means partly outside. Three or more of the same kind share one entry, with a `count` and their `rects`. With a node, only what the zoomed picture shows |
| `off_screen` | How many known things are outside the picture, and some of their names |
| `drawn_by` | The renderer and graphics device |
| `crop`, `zoom` | With a node: the part shown, and how much it was enlarged |
| `beside` | With `--beside`: `image`, the shot with that picture to its right, and light numbers for the `shot` and the `reference` |
| `camera` | With `--from`: where the camera stood, `from`, and the point it looked at, `at` |
| `marked`, `unmarked` | With `--marks`: how many boxes were drawn, and how many nodes made in code without a name were left out |
| `not_as_players_see`, `potato` | Said when the picture isn't drawn the way players see the game. See [Pictures](#pictures) |

Positions are pixels in the full picture, from the top left, the same pixels clicks use. Black bars around the game are not part of the picture, and a game drawn small and enlarged (stretch mode `viewport`) gives the small picture. `--marks` draws a named box around
everything listed, except nodes made in code without a name (Godot calls them `@Sprite2D@534`), which on a level of
tiles would cover the picture. `--marks Player,Ghost*,enemies,Area2D` boxes only what has one of those names (`*` for
any letters), groups or classes, the unnamed ones too. A node to zoom in on goes before it: `look Player --marks`. Naming a node, by name or path, zooms in on it. `seen` covers sprites, UI,
2D hitboxes, 3D things (meshes, sprites, labels, particles: the box around them as the camera sees it, `cut_off`
when part is behind the camera) and the game's own [marks](fitting-a-game.md#marks). It reports where things are,
not whether something covers them: check the picture for that.

`--from x,y,z` sees a 3D game from another place, in the game's world units, for this one picture: a second camera
with the game camera's settings stands there, and the game's own camera is back afterwards. It looks at `--at`, a
point or a node; without `--at`, at the node zoomed in on; without either, the way the game's camera faces. `seen`
and the boxes of `--marks` are then as this camera sees them. The game doesn't advance and doesn't notice.

`--beside` puts another picture next to the shot, such as a mockup or a shot from a real computer,
scaled to the same height. The light numbers, each from 0 to 1, are `darkest` and `brightest` (the
darkest and brightest hundredth of the pixels), `middle` (the middle brightness) and `saturation`
(how colorful it is on average). They show at a glance whether a scene came out too dark, washed
out or grey.

## profile

`modot profile "<moves>" [--for TIME] [--bot [res://path.gd]]`

Plays exactly like `play`, but draws every tick and measures. Under `profile`:

| Field | What it is |
| --- | --- |
| `frame_cpu_ms`, `frame_gpu_ms` | Time to draw a frame, on the processor and on the graphics card. Only when the game can draw |
| `physics_ms`, `process_ms` | Godot's physics and process steps per tick, the game's own code included |
| `draw_calls`, `objects_drawn`, `primitives` | What each frame drew |
| `nodes`, `orphan_nodes`, `objects`, `resources`, `memory_mb`, `video_memory_mb` | Counts at the `start` and `end`. Orphan nodes that grow are a leak |
| `most_nodes` | The five kinds of node there are most of |
| `slowest_ticks` | The three slowest ticks: play to just before one and `look` |

Times have `avg`, `p95` and `max`. For frame times that mean something, the graphics card must draw:
start with `--draw hidden` (Linux) or `--draw window`, and not in potato mode. `note` says when frames
were drawn by the processor or not at all.

## film

`modot film "<moves>" [--for TIME] [--bot [PATH]] [--fps N] [--out FILE.mp4] [--quiet]`

Exactly like `play`, but records. Returns `video`, if ffmpeg is installed, and `sheet`: one image
with up to nine stills, read left to right and top to bottom. `--quiet` keeps only `video`, `sheet`,
`note`, `errors` and warnings. `sheet_seconds` gives the time of
each. Keep films short, as every picture takes time to draw. `--fps` is 30 by default, and 15 in
potato mode.

## Pictures

`look` and `film` need a game that was started able to draw. `--draw` on `start` decides:

| Mode | What happens |
| --- | --- |
| `auto` | The default: `hidden` if possible, otherwise `off`. Never opens a window by surprise |
| `hidden` | Draws on an invisible display. Linux with Xvfb only |
| `window` | Opens a real window, on any system with a screen. Leave it open while modot works |
| `off` | Doesn't draw. The fastest, and what `try`, `curve` and `check` always use |

Set the `MODOT_DRAW` environment variable to change the default.

**Which renderer.** `--renderer auto`, the default, uses the game's own renderer on the graphics
card, hidden or in a window: Forward+ and Mobile use Vulkan, which reaches the card even on the
invisible display. Only when no card can be used does it fall back to OpenGL (Godot's Compatibility
renderer) drawn by the processor, which works everywhere but is slow and looks different.
`project` always keeps the game's own; `compatibility` always uses OpenGL. Standalone modot plays 3D
games with its second, larger Godot, picked by itself when a scene, script or model of the game uses 3D. That one
has Forward+ and Mobile too, through Vulkan (on macOS only where MoltenVK or another Vulkan loader is installed); its small one for 2D games has OpenGL only, and so
did the 3D one before the release after 0.5. When the renderer used isn't the game's, the answer says which it is and why. `drawing` in the answer of `start` names the `adapter`, and `software: true` means the
processor draws.

**When a picture isn't what the player sees,** `look` and `film` say so in their own answer:
`not_as_players_see` when it was drawn with another renderer than the game's, for example
"Not what the player sees: drawn with OpenGL (Compatibility) because the graphics driver has no Vulkan here,
and the game uses Forward+". The reason is one of: as asked (`--renderer compatibility`), the Godot that
standalone modot uses for this game has OpenGL only, or the graphics driver has no Vulkan (or Metal).

**Potato mode** draws the light way on purpose: OpenGL, by the processor if need be, without extra
samples (no anti-aliasing), with smaller film stills at 15 per second. Ask for it with
`start --potato`, or set `MODOT_POTATO=1` to keep it on. Without a graphics card modot goes into it by
itself, and also when the renderer asked for can only be drawn by the processor here (OpenGL on the
invisible display, or standalone modot there). Either way **every answer** carries `potato`, which says why, so nobody judges light,
shadows or effects by those pictures.

Pictures are saved outside the project, so Godot doesn't import them: in `~/.cache/modot` on Linux,
`~/Library/Caches/modot` on macOS and `%LOCALAPPDATA%\modot\pictures` on Windows. modot doesn't
delete them.

**Xvfb without admin rights.** modot looks for `~/.local/share/modot/xvfb/usr/bin/Xvfb`, so unpack
the package there. On Debian or Ubuntu:

```sh
cd "$(mktemp -d)" && apt-get download xvfb
dpkg-deb -x xvfb_*.deb ~/.local/share/modot/xvfb
```

On Fedora, including image-based ones where nothing can be installed:

```sh
cd "$(mktemp -d)" && dnf download xorg-x11-server-Xvfb
mkdir -p ~/.local/share/modot/xvfb && rpm2cpio xorg-x11-server-Xvfb-*.rpm | (cd ~/.local/share/modot/xvfb && cpio -idm)
```

On Arch:

```sh
cd "$(mktemp -d)" && curl -fsSLo xvfb.pkg.tar.zst https://archlinux.org/packages/extra/x86_64/xorg-server-xvfb/download/
mkdir -p ~/.local/share/modot/xvfb && tar --zstd -xf xvfb.pkg.tar.zst -C ~/.local/share/modot/xvfb usr
```

**Libraries.** Besides Xvfb, Godot opens libXcursor and libXi to draw (`apt install libxcursor1 libxi6` on Ubuntu
24.04, where Xvfb brings the rest). A desktop has them. When a game or the display can't start because a library is
missing, the answer says so in `missing`, with the command that installs it in `install`.

If `modot start --draw hidden` then says the display did not start, its log names what is missing.
`ldd ~/.local/share/modot/xvfb/usr/bin/Xvfb | grep "not found"` lists missing libraries; unpack
their packages into the same folder and add its `usr/lib` or `usr/lib64` to `LD_LIBRARY_PATH`. A
desktop computer usually has them all already.

Or point `MODOT_XVFB` at the program, wherever it is.

## do

`modot do <name> [args...]`

Calls the game's `modot_<name>` method, on the node in the `modot` group, or else on the running scene's
root. Arguments are read as JSON where possible, so `5` is a number. Returns `result` and the new
`state`. An unknown name lists the ones that exist.

## try

`modot try "<file>.json:<path><op><value>" ... [--seeds 1,2,3] [--for 3m] [--bot PATH] [--scene res://level.tscn] [--jobs 2] [--arg ARG]`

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

`modot curve [--bots idle,bot] [--seeds 1,2,3] [--for 5m] [--slice 30s] [--show time,level] [--scene res://level.tscn] [--jobs 2] [--arg ARG]`

Plays every bot on every seed. Bot names are files in `res://modot/`, without `.gd`. For each bot:
`runs` is how each seed ended, and every metric is a list with its average at the end of each
slice. `still_playing` counts the runs that had not ended by then. A run counts toward the averages up
to the slice it ended in, so once runs drop out, only the strong ones are being averaged.

`--jobs` is how many games run at once. The number of physical CPU cores is a good value.

`try` and `curve` start every game in the main scene, or in `--scene`. If that is a menu, the bots have nothing to
play: `bot_waited` then says in how many runs they waited, and for how many ticks at most. Give `--scene` the level.

## check

`modot check`

Loads every script and scene, except in `addons/`, and lists the `broken` ones. It finds code that
doesn't compile and missing files, not mistakes that only happen during play.

`quiet_sounds` lists sound players in scenes that nobody would hear (`silent`: a volume of -60 dB or less) or that
name a bus that doesn't exist (`no_bus`), and buses that are muted or at -60 dB or less. Sounds a script makes are
checked while playing, in [`sounds`](#sounds).

The .NET build of Godot complains at every start when .NET is not installed. Those lines are about
Godot, not the game, so they are left out of `errors`, and `note` says so. GDScript works; C# doesn't.

## import

`modot import [--all] [--trust-models]`, `modot import FILES [setting=value ...]`

Without files, imports new art, sound and models now, and says what failed. With files, it shows
their import settings, or changes them and imports again: see [Making a game](making.md#files). Other commands do this quietly before
they start a game. This one tells you whether Godot managed it:

```json
{"ok": false, "imported": 158, "failed": [{"file": "models/crate.glb", "error": "..."}], "unknown": ["art/logo.psd"], "seconds": 41.2}
```

`imported` counts the files that went in. `failed` has each file Godot could not import, with its
`error`, and `ok` is then false. `unknown` lists art, sound and video formats Godot has no importer
for, such as `.psd` and `.mp4`, so they are not ignored without a word. Plain project files are not
listed. Long lists are cut at 50, and `more_failed` and `more_unknown` say how many are left.

Without `--all` it imports what changed. A file that failed is not tried again until it changes.
`--all` looks at every importable file, and reports the ones that failed before as well; `checked`
says how many it looked at. `imported` counts only what was imported this time: when nothing changed,
Godot is not started and `imported` is 0. To retry a failed file, fix it, or delete its `.import` file.

`.blend` files are imported by running Blender. Godot finds it through its editor setting
`filesystem/import/blender/blender_path`. Without it, the file fails with an error that says so;
exporting the model as `.glb` needs no Blender.

**Models Godot can't import, and models written as scripts** (`.stl`, `.3mf`, `.ply`, `.off`, `.usda`, `.usdz`,
`.amf`, `.x3d`, `.wrl`, `.vox`, and `.sculta` scripts) become `.glb` files through
[sculta](https://github.com/wrong-nebula/sculta) when it is installed. sculta is a separate program under the
GPL-3.0: modot runs it and never ships it. modot finds it through `MODOT_SCULTA` (a full path), then `PATH`, then
modot's own folder (`~/.local/share/modot/sculta/` on Linux). A sculta or bwrap in the current folder or in the
project is never taken, nor one found through a relative `PATH` entry. Each `.glb` is written beside its source, with `.glb` after the whole
name (`models/crate.sculta` → `models/crate.sculta.glb`), whenever it is missing or older than its source, and is then
imported like any other model. The same source gives the same `.glb`, byte for byte. A script can load files from its
own project only.

A model file can name other files (USD layers, VRML and X3D `url`s, XML entities), and sculta can't be told to keep
a conversion to the project. So **on Linux, modot runs sculta inside [bwrap](https://github.com/containers/bubblewrap)**:
it sees the system's programs and the project, read-only, and a new folder to write the `.glb` into, with no
network, no home folder and no `/etc`. Where bwrap isn't there (macOS, Windows, or Linux without it), models are
not converted on their own; `needs_trust` lists them, with one line:

```
converting models/ship.usdz needs sculta confined (bwrap on Linux); run `modot import --trust-models` to convert anyway
```

`--trust-models` converts them unconfined: only for models you trust. `.sculta` scripts still run there, with
`--no-fs`, so they can't load any file, or with the flag, with their project only.

```json
{"ok": true, "imported": 2, "failed": [], "unknown": [], "converted": [{"file": "models/crate.sculta", "into": "models/crate.sculta.glb"}], "sculta": "0.5.1", "seconds": 1.2}
```

A source that sculta can't turn into a model is in `failed`, with sculta's error, and no `.glb` is written.
Without sculta, `needs_sculta` lists them with how to get it, and the rest is imported as usual. Other commands
that start a game make the `.glb` files first too, and say so in `models`. `--all` makes them all again.

## test

`modot test [NAME ...] [--limit 60s] [--jobs 2] [--keep-user-data | --user-data DIR] [--arg ARG]`

Runs the game's own tests: scripts in `res://tests` that extend `SceneTree`. Names pick some of
them. `ok` is true when all passed, and `tests` has each result: `said`, the last line it printed, or
`output` and `errors` when it failed. A test fails if it exits with
anything but 0, logs an error, gets stuck after a script error, or passes the `--limit`. A test whose script has a
line `# modot: limit 15m` has that limit instead, and each result says its `limit` in seconds. Scripts with a line
`# modot: not a test` are left out, and listed in `skipped`; named, they run. Tests run
headless, so what only the renderer keeps, such as a `MultiMesh`'s transforms, reads back empty. See
[writing tests](fitting-a-game.md#tests), which says how to check what is drawn.
Each test has a fresh user:// of its own, as games from `start` have, so tests side by side don't share saved
files; `--keep-user-data` and `--user-data DIR` work as for `start`.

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

## new, edit, project, move, uses, unused, import

See [Making a game from the command line](making.md).

## build

`modot build [--for linux,linux-arm,windows,macos,web] [--web] [--threads] [--web-template ZIP] [--no-check] [--out FOLDER] [--allow-unchecked]`

Packages the finished game for people to play. Without `--for`, it builds for this computer's system.
Results go to `builds/` in the project, or to `--out`, replacing only folders modot made: for each system, a folder and a `.zip` of it.
You don't need export presets or Godot's export templates.

A build takes a while, and says what it is doing: short progress lines go to **stderr** (downloading which file and
how big, packing, assembling each system, trying the game), while stdout stays the one JSON answer. The first build
for a system downloads its player, 15 to 23 MB for a 2D or a 3D game (for example 18.4 MB and 22.7 MB on Linux x86_64,
19.3 MB and 23.3 MB on Windows), then takes roughly two minutes; later builds take about two minutes, without the download.
Don't stop it while the lines keep coming.

| Key | Meaning |
| --- | --- |
| `program` | What the player runs |
| `zip` | The same thing, ready to send |
| `starts` | `true` if the finished game ran for 2 seconds without errors. Builds for other systems can't be tried here, and say so |

- A game with broken scripts is not built. If the finished game has errors, `ok` is false.
- The first build for a system downloads a small player (from modot's releases) and keeps it. Games that use 3D get
  a larger one that has it. The download must match the release's `SHA256SUMS.txt`; if it doesn't, it is not used,
  and the error names the `file`. A release without `SHA256SUMS.txt` is refused too, unless `--allow-unchecked` is
  given: then the build goes on and `warnings` says the download wasn't checked. Such a download is kept apart and
  used only with `--allow-unchecked` again. A kept player is checked again each time it is used, and downloaded
  again if it changed.
- 3D games keep their own renderer (Forward+ or Mobile, through Vulkan) when every system's
  player has it; on a computer without Vulkan, the finished game falls back to OpenGL by itself. 2D games, and 3D
  games built with players from before the release after 0.5, use Godot's Compatibility renderer (OpenGL), and a `note` says so if
  the game is set to another. `renderer` in the answer names the one the built game uses.
- `modot/`, `tests/` and `test/` are left out. JSON, text, CSV and config files are included. If the project
  has an `export_presets.cfg`, the first preset's own include and exclude filters are used as well.
- **`--web`** (or `--for web`) builds for the browser: `<name>-web/` with `index.html`, `<name>.js`, `<name>.wasm` and
  `<name>.pck`, and `<name>-web.zip` holding the same files flat. Without `--for`, `--web` builds only that; add
  `--for linux,windows` for both. The game is packed for the Compatibility renderer (OpenGL, which is all browsers
  give). The player is Godot's own web export template, which modot renames and fills in as Godot's exporter does;
  no editor and no export preset are needed. It is the **single-threaded** template (`web_nothreads_release.zip`),
  which runs from any plain web server, with no COOP/COEP headers; `--threads` takes the threaded one
  (`web_release.zip`), which only runs on a page served with `Cross-Origin-Opener-Policy: same-origin` and
  `Cross-Origin-Embedder-Policy: require-corp` (and over https, or localhost).
  The template is found in `--web-template`, then `MODOT_WEB_TEMPLATE`, then next to standalone modot, then in
  Godot's export templates folder for the Godot that makes the pack (the editor's Manage Export Templates fills it;
  or unpack `templates/web_nothreads_release.zip` from the export templates download there). Its version must be
  that Godot's, or the pack won't load. Without it the error says where it looked.
  The answer's `built.web` has `folder`, `page`, `zip`, `megabytes`, `threads`, `serve` and `starts`. `starts` is
  checked by loading the page in a headless Chromium-based browser and seeing the engine's first console line and a
  first frame that isn't one flat colour; `console`, `colours` and `errors` say what it saw. With no browser it says
  `not tried`; `--no-check` skips it. The browser is `MODOT_BROWSER` (a full path), or Chrome, Chromium or Edge found on
  PATH as modot finds its other programs (one in the current folder or in the project is never used, so a game can't
  bring its own), in a Playwright download, or in the usual place on macOS and Windows.
  On Linux and macOS modot drives the browser over pipes (`--remote-debugging-pipe`): it opens no port, so no other
  program can reach it. On Windows a pipe can't be handed to the browser that way, so there it listens for DevTools on
  127.0.0.1 only, with a fresh profile, for the seconds the check runs. It only opens modot's own local server.
- **Icon and version:** the project's own `application/config/icon` (PNG, SVG, WebP or JPG, drawn by Godot at 16 to 512
  pixels) and `application/config/version` (and `application/config/description`) go into every build, with no extra tools:
  - Windows: the program's icon and its version resource (what the file's Properties shows: product name, file and
    product version, description). modot writes the resource section itself, as Godot's exporter does, and keeps the
    program's other resources such as the manifest. The old resource section is left unused and a new one is added.
  - macOS: `Resources/<name>.icns` and `CFBundleIconFile` in `Info.plist`.
  - Linux: `<name>.desktop` and `<name>.png` beside the program. The launcher file finds the program next to itself; to
    put the game in a menu, copy it to `~/.local/share/applications/` and the `.png` to
    `~/.local/share/icons/hicolor/256x256/apps/`.
  - Web: `favicon.png` and the page's `<link rel="icon">`.
  A game with no icon keeps the player's own, and a version only is still written. If the icon can't be drawn or a program
  has no room for the new resources, the build goes on and `warnings` says so.
- **Not covered:** GDExtension plugins, code signing and phone builds. Use
  Godot's export for those. Windows and macOS warn players about
  unsigned games, and macOS games run on Apple's own chips, not Intel Macs.

## serve

`modot serve FOLDER [--port 8060] [--host 127.0.0.1]`

Serves a web build (the `<name>-web` folder `modot build --web` made) until you stop it with Ctrl-C. It prints one
JSON line first: `serving` (the address), `folder` and the `headers` it sets. It sets the COOP, COEP and CORP headers
the threaded build needs, serves `.wasm` as `application/wasm`, and turns caching off so a new build shows at once.
It needs no project. `--port 0` picks a free port. Only this computer can reach it unless `--host` says otherwise.

## export

`modot export [PRESET] [--out FILE] [--scene res://x.tscn]`

A release build of one of the project's own export presets (`export_presets.cfg`, made in Godot's editor under
Project > Export), the first one without a name. It imports new art first, refuses broken scripts as `build` does,
and needs a full Godot with Godot's export templates; standalone modot's players can't export.

| Key | Meaning |
| --- | --- |
| `exported` | The program, or the file the preset makes |
| `pck` | The game's data, when the preset keeps it beside the program |
| `megabytes` | Both together |
| `override` | The `override.cfg` that `--scene` wrote |

- Without `--out`, it goes where the preset's export path says, or to `builds/<preset>/` in the project.
- For Linux, Windows and macOS presets, modot looks for the template first. When it is missing, the error names the
  file and the folder Godot looks in. Install them from the editor (Editor > Manage Export Templates), or unpack
  the export templates download there. A preset's own custom template is used as it is.
- A release build takes no scene on its command line. `--scene` writes an `override.cfg` beside the program that
  sets the main scene, so the same build starts another scene. Not for macOS apps.
- `build` is the other way: no presets and no templates, modot's small players, and it checks that the game starts.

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

## log

`modot log [--lines 40]`

The last lines the game printed, with Godot's own messages, in `lines`. `of` says how many there are
in all, and `running` whether the game still runs. The lines stay after the game ends, until the next
`start`. It starts no game.

## stop

`modot stop`

Closes the game, or the one named by `--session`. It also closes itself after 15 minutes without a command.
A game that doesn't answer, even one stuck in an endless loop, is ended by the system, and killed if need be: only
that game's own process, never others by name, and only once it is sure the number is still that game's.
`stopped` is false when no game was running.

A game that has ended but is still listed as `<defunct>` counts as ended. That happens in a container whose first process
doesn't reap its children, so start containers with `podman run --init` or `docker run --init`.

## Troubleshooting

| Problem | Fix |
| --- | --- |
| `modot: command not found` | Run `pipx ensurepath` or `uv tool update-shell`, then open a new terminal |
| `This game uses 3D, and modot-player3d is missing` | Unpack the latest standalone modot again: older ones had no 3D |
| `Godot not found` | Install it, use standalone modot, or set the `MODOT_GODOT` environment variable to the program |
| `This needs a game that can draw` | See [Pictures](#pictures) |
| Colors or effects look wrong in pictures | They were drawn with OpenGL. Use `modot start --draw window` |
| Textures, sounds or fonts fail to load | modot imports what changed when the game starts, so run `modot start` again. To import everything again, delete the project's `.godot` folder first |
| `Not started: these files are broken` | Fix the files in `broken`; `errors` has the lines |
| `The game did not start` | Read `errors`, then run `modot check` |
| `note` says this is the .NET build | Install .NET for C#, or point `MODOT_GODOT` at the standard build |
| My edit has no effect | Run `modot start` again |
| The same seed gives different results | Something uses `randf()` or the real clock. See [seeds](fitting-a-game.md#seeds) |
| `try` says there was no difference | The changed value wasn't used in that time. Play longer with `--for` |
| `still_playing` drops and averages jump | Weak runs ended, so only strong ones are being averaged |
| Everything is stuck | `modot stop`. The game's log is `game.log`, under `modot-<user>` in `$XDG_RUNTIME_DIR`, else `~/.cache/modot/sessions` (`~/Library/Caches/modot/sessions` on a Mac), else `modot-<user>` in the temporary folder, which is the only place on Windows. modot refuses a folder there that is a link, belongs to someone else, or others can write to |

With Godot 4.5 or newer, games run by modot don't see real controllers, so you can play something else with yours meanwhile. Real
keyboards are unbound from the game's actions; code that reads keys directly can still see one typed
into a `--draw window` game.
The game listens only on 127.0.0.1, answers only connections from 127.0.0.1, and needs a random token that is new
each session, compared so that the time taken tells nothing, in every message. A new connection is kept aside until it
sends the token, so one that says nothing or the wrong thing can't cut off modot. The token reaches the game in a file only you can read,
which the game deletes at once, never on its command line, which anyone can list. eval, debug and `play --until`
run any code with your rights, files included, so they are off unless switched on with `start --allow-eval` or
`MODOT_ALLOW_EVAL=1`. None of this goes into a game made by `modot build`: the harness is never part of the project, and the finished game's program has no debugger.
