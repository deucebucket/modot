# The trimmed Godot

Standalone modot carries its own Godot 4.8, cut down from the real source. Nothing was rewritten: these
are Godot's own build options, one small patch, and data left out. It comes as five programs:

| Program | Job | Cut |
| --- | --- | --- |
| `modot-player` | Plays, tests and draws a 2D game for an agent | The whole editor, 3D, Vulkan, and unused modules |
| `modot-player3d` | The same for games that use 3D. modot picks it by itself | Like the player, but keeps 3D, its physics and navigation, CSG, GridMap and glTF |
| `modot-importer` | Turns new art, sound, fonts and 3D models into Godot's formats, and packs finished games | Vulkan, unused modules, translations and help. Refuses to open an editor or project manager |
| template | Runs the games `modot build` makes, for the people who play them | Like the player, and can't be pointed at other projects |
| template3d | The same for games that use 3D | Like `modot-player3d`, and can't be pointed at other projects |

| Linux, x86_64 | On disk | Download |
| --- | --- | --- |
| Official Godot 4.8 editor | 139 MB | |
| `modot-player` | 52 MB | 20 MB |
| `modot-importer` | 72 MB | 29 MB |
| template | 48 MB | 18 MB |

The player and template are built for speed. Built for size instead, the player was 36 MB but took 12% or more
longer per tick. On Windows and macOS they also include [ANGLE](https://chromium.googlesource.com/angle/angle),
which draws through Direct3D or Metal when the graphics driver has no usable OpenGL.

## What still works

2D nodes, physics, navigation and tile maps, UI, GDScript, shaders and visual shaders, particles, animation, every
common image, sound and font format, text in any script, TLS, ENet, WebSocket, and controllers in finished games.

## What doesn't

- 3D, and what Godot removes with it: `WorldEnvironment` (so no 2D glow), and meshes such as `QuadMesh`
- the Forward+ and Mobile renderers. Everything is drawn with Compatibility (OpenGL)
- C#, XR, WebRTC, UPnP, glTF and FBX
- Wayland and screen readers. On a Wayland desktop, games run through XWayland

Use the add-on version of modot with a full Godot for those.

## Build it yourself

You need git, Python, a C++ compiler and [what Godot needs to build](https://docs.godotengine.org/en/4.8/engine_details/development/compiling/index.html).
From the root of this repo, for Linux on x86_64:

```sh
pip install scons zstandard
engine/build.sh player platform=linuxbsd arch=x86_64      # the result is in out/
```

Run it for `player3d`, `importer`, `template` and `template3d` too, deleting `source/` in between when moving to or from `importer`. Use
`platform=windows arch=x86_64` in Git Bash, or `platform=macos arch=arm64`. Link-time optimization needs
about 12 GB of memory; remove `lto=full` from `common.txt` to do without.

To use the results, put `modot-player` and `modot-importer` in one folder and set `MODOT_ENGINE` to it.

| File | What it is |
| --- | --- |
| `common.txt`, `player.txt`, `importer.txt`, `template.txt` | Build options |
| `cut.sh`, `no-editor.patch` | What is removed from the source first |
| `build.sh` | Builds one program |
| `launch.py`, `try_standalone.py` | Where the standalone program starts, and its test |

[The workflow](../.github/workflows/engine.yml) builds all of it on every system for a `v*` tag, and makes a release.
Started by hand on main, it makes the engines that every pull request's tests use. A pull request that changes the
engine builds Linux x86_64 only, and every system once it has the label `ready`.

Godot is MIT licensed. Its license and those of its parts come with every download and every built game.
