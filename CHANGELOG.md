# Changelog

Versions follow [semantic versioning](https://semver.org). Before 1.0, a new minor version may change commands.
What is planned is in the [milestones](https://github.com/deucebucket/modot/milestones).

## Unreleased

- **`modot new`** makes a project that already runs.
- **`modot edit`** makes and changes scenes and resources with Godot's own checks. All steps are saved, or none,
  and it refuses to save anything Godot would drop.
  Steps for sprite sheets, tile sets and painting tile maps.
- **`modot project`** changes settings, input actions, autoloads and audio buses.
- **`modot move`**, **`uses`**, **`unused`** and **`import`** do what the editor's FileSystem and Import docks do.
- **`modot doc`** looks up or searches Godot 4.8's whole class reference, without a network.
- A game without a main scene says so at once.
- **`modot eval`** runs GDScript inside the running game and returns the last line's value, what it printed and what
  changed. `play --until '<condition>'` stops as soon as something is true.
- **`modot debug`** plays a new game under Godot's debugger and stops at the first script error, or at a line, with
  the call stack and every variable. `debug --slowest` lists the script functions that take the time.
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
