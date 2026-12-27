# Changelog

Versions follow [semantic versioning](https://semver.org). Before 1.0, a new minor version may change commands.
What is planned is in the [milestones](https://github.com/deucebucket/modot/milestones).

## Unreleased

- **A game that ended but is still listed as defunct counts as ended**, so `stop` and `start` no longer say they
  could not end it in a container whose first process doesn't reap children (use `--init` there). Docs: where
  `--replace` goes, how to remove the starter files `modot new` leaves, `curl` and `ca-certificates` on a bare Linux.
- **Art and sound from code:** making.md has a recipe: a tool script that draws a PNG and writes WAVs, run with
  `eval`, and music set to loop through `modot import`. `eval` with `get_tree()` or `get_node()` says in `hint` to
  use `tree`, `root` and `$Name`, and after a scene change it answers with the new scene, without a stray error.
- **`look --marks` on busy levels:** nodes made in code without a name (`@Sprite2D@534`) get no box, and the
  answer counts them in `unmarked`. `--marks Player,Ghost*,enemies,Area2D` boxes only those names, groups or
  classes. A node to zoom in on now goes before `--marks`: `look Player --marks`.
- **Bots in games that start on a menu:** with nothing in the `modot` group, a bot is no longer called with
  `null`; it holds nothing and waits, and `play`, `try` and `curve` say so in `bot_waited`. `try` and `curve` take
  `--scene`, to start in the level. fitting-a-game.md has the ways to get a bot past a menu.
- **Hearing the game:** `play`, `film`, `profile`, `do` and `eval` list in `sounds` each sound that played: its
  stream, bus, volume and whether it loops, and `silent` (muted bus, -60 dB or less) or `loud` (above 0 dB
  after its buses). `check` lists `quiet_sounds`: players in scenes nobody would hear or whose bus doesn't exist,
  and muted buses.
- **UI layout without the editor:** the `edit` step `layout Box center` (or `full rect`, `top wide` and the rest of
  the editor's anchor menu) places a Control, and `set .anchors_preset = 15` does the same or says why not, never
  saving a layout of nothing. making.md has a recipe for menus, containers and wrapping text.
- **Models from scripts, and models Godot can't import**, through [sculta](https://github.com/wrong-nebula/sculta)
  when it is installed (a separate program, never shipped): `.sculta` scripts and `.stl`, `.3mf`, `.ply`, `.off`,
  USD, `.amf`, X3D/VRML and `.vox` files become `.glb` files beside them before importing. Without sculta they are
  listed as `needs_sculta`. Models are converted on their own only inside bwrap on Linux, which keeps sculta to the
  project; elsewhere `modot import --trust-models` converts them.

## 0.5.0

- **3D in standalone modot:** a second trimmed Godot with 3D drawn by OpenGL (glTF, CSG, GridMap, Godot Physics
  3D, Jolt, 3D navigation) comes in the download and is picked by itself when a project uses 3D. The importer
  takes glTF and FBX, and `modot build` packages 3D games with a template that has 3D.
- **`look` in 3D:** `seen` gives real boxes around 3D things, and `--from x,y,z` with `--at` puts the camera
  elsewhere for one picture.
- **`modot new`** makes a project that already runs.
- **`modot edit`** makes and changes scenes and resources with Godot's own checks. All steps are saved, or none,
  and it refuses to save anything Godot would drop.
  Steps for sprite sheets, tile sets and painting tile maps.
- **`modot project`** changes settings, input actions, autoloads and audio buses.
- **`modot move`**, **`uses`**, **`unused`** and **`import`** do what the editor's FileSystem and Import docks do.
- `modot import` without files imports now and names the files that failed; with files it shows or changes
  their import settings. It counts only what really imported, and says when Blender is needed and not set.
- **`modot doc`** looks up or searches Godot 4.8's whole class reference, without a network.
- A game without a main scene says so at once.
- **`modot eval`** runs GDScript inside the running game and returns the last line's value, what it printed and what
  changed. `play --until '<condition>'` stops as soon as something is true.
- **`modot debug`** plays a new game under Godot's debugger and stops at the first script error, or at a line, with
  the call stack and every variable. `debug --slowest` lists the script functions that take the time.
- **`modot profile`** plays like `play` and measures frame times, draw calls, memory and node counts.
- **`modot log`** shows the last lines the game printed, also after it ended.
- `look --quiet` and `film --quiet` answer with only the files made and the warnings.
- `do`, `feel` and `over` use the running scene's root when no node is in the `modot` group, so a scene started
  by name works without setup.
- `play` takes key combinations (`key ctrl+s`), actions held part way (`hold right@0.5 1s`), and a finger
  (`touch`, `swipe`).
- The game's keys and mouse buttons are bound once to a device of modot's own, so no `play` starts with an action
  just released, and a person at the same computer can't press them.
- eval, debug and `play --until` run any code with the user's rights, so they are off unless switched on:
  `modot start --allow-eval`, `debug --allow-eval`, or `MODOT_ALLOW_EVAL=1`. `start` says when they are on.
- eval code that never lets go of the game ends the game after `--limit` and 5 s, with an error saying so.
- `modot stop` ends a stuck game for certain: it asks, then has the system end it, then kills it, by its own
  process number only.
- The game answers only connections from 127.0.0.1, compares the token in constant time, and answers a request
  without a command with an error instead of leaving it waiting. A new connection can't cut off the one talking
  to the game until it has sent the right token.
- `stop` leaves a program alone that has taken over a closed game's process number.
- `play` with a bot that doesn't load answers at once with the reason, instead of waiting.
- Wrong words on the command line get one JSON answer with the usage, and a hint for `--arg=-x`.
- `check` and the file commands leave alone folders that are projects of their own.

## 0.4.0

- **Standalone modot:** one download with a trimmed Godot 4.8 inside, for Linux, Windows and macOS. Needs no Godot
  or Python, has no editor, and runs 2D games. The add-on that works beside a full Godot stays.
- **`modot build`** packages a finished 2D game for Linux, Windows and macOS, and checks that it starts.
- Games run by modot no longer see or rumble real controllers.
- `look` lists crowds once, and a zoomed picture lists only what it shows.
- Text in any language prints correctly on Windows.
- **Keys, the mouse and typed text** in `play` and `film`: `hold key:w 2s`, `turn 200 -50 1s` for mouse look,
  `click Menu` on a pixel or a node, drags, the wheel and `type "Hello"`.
- **Pictures on the graphics card:** the game's own renderer draws, hidden or in a window, and OpenGL on the
  processor is only the last way out. `start` says what draws; `look` and `film` say when a picture isn't what the
  player sees. Potato mode (`--potato`, `MODOT_POTATO`) draws the light way on purpose, and every answer says so.
- `look --beside picture.png` puts a reference next to the shot, with light numbers for both.
- The .NET build of Godot no longer makes `check` fail for a GDScript game.
- Every pull request is also tested on the trimmed Godot.

## 0.3.0

- `modot test` runs a game's own tests, `--session` keeps several games open, and new art is imported by itself.
- Games with broken scripts are refused, and short action names find the game's own actions.

## 0.2.0

- `look`, `film` and `curve`. Linux, macOS and Windows.

## 0.1.0

- `start`, `play`, `feel`, `do`, `try`, `check` and `stop`.
