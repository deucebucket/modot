# Changelog

Versions follow [semantic versioning](https://semver.org). Before 1.0, a new minor version may change commands.
What is planned is in the [milestones](https://github.com/deucebucket/modot/milestones).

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
