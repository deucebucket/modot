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
- `play` can use the mouse, keys, text, touch and analog sticks, and stop at a condition with `--until`.
- **`modot eval`** runs GDScript in the running game. **`modot debug`** stops at errors and lines and shows every variable.
  **`modot profile`** finds the slowest functions and leaks.
- `look` gives the right places in games with stretch mode `viewport`.
- A game without a main scene says so at once.

## 0.4.0

- **Standalone modot:** one download with a trimmed Godot 4.8 inside, for Linux, Windows and macOS. Needs no Godot
  or Python, has no editor, and runs 2D games. The add-on that works beside a full Godot stays.
- **`modot build`** packages a finished 2D game for Linux, Windows and macOS, and checks that it starts.
- Games run by modot no longer see or rumble real controllers.
- `look` lists crowds once, and a zoomed picture lists only what it shows.
- Text in any language prints correctly on Windows.

## 0.3.0

- `modot test` runs a game's own tests, `--session` keeps several games open, and new art is imported by itself.
- Games with broken scripts are refused, and short action names find the game's own actions.

## 0.2.0

- `look`, `film` and `curve`. Linux, macOS and Windows.

## 0.1.0

- `start`, `play`, `feel`, `do`, `try`, `check` and `stop`.
