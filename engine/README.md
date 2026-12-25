# The trimmed Godot

Standalone modot carries its own Godot 4.8, cut down from the real source. Nothing was rewritten: these
are Godot's own build options, one small patch, and data left out. It comes as five programs:

| Program | Job | Cut |
| --- | --- | --- |
| `modot-player` | Plays, tests and draws a 2D game for an agent | The whole editor, 3D, Vulkan, and unused modules |
| `modot-player3d` | The same for games that use 3D. modot picks it by itself | Like the player, but keeps 3D, its physics and navigation, CSG, GridMap, glTF, and the Forward+ and Mobile renderers |
| `modot-importer` | Turns new art, sound, fonts and 3D models into Godot's formats, and packs finished games | Vulkan, unused modules, translations and help. Refuses to open an editor or project manager |
| template | Runs the games `modot build` makes, for the people who play them | Like the player, and can't be pointed at other projects |
| template3d | The same for games that use 3D | Like `modot-player3d`, and can't be pointed at other projects |

| Linux, x86_64 | On disk | Download |
| --- | --- | --- |
| Official Godot 4.8 editor | 139 MB | |
| `modot-player` | 52 MB | 20 MB |
| `modot-player3d` | 72 MB | 28 MB |
| `modot-importer` | 75 MB | 30 MB |
| template | 48 MB | 18 MB |
| template3d | 66 MB | 26 MB |

On every system, on disk and as a download (a zip, as the workflow packs it), in MB:

| Program | Linux x86_64 | Linux ARM | Windows x86_64 | macOS ARM |
| --- | --- | --- | --- | --- |
| `modot-player` | 51.8 / 19.9 | 48.9 / 19.1 | 53.8 / 20.9 | 49.9 / 17.3 |
| `modot-player3d` | 71.5 / 28.1 | 66.8 / 27.0 | 71.4 / 28.2 | 66.4 / 23.6 |
| `modot-importer` | 74.6 / 30.1 | 73.6 / 29.0 | 88.6 / 36.5 | 60.1 / 26.0 |
| template | 47.9 / 18.4 | 45.0 / 17.8 | 49.7 / 19.3 | 43.2 / 15.5 |
| template3d | 66.2 / 26.3 | 61.9 / 25.2 | 66.2 / 26.2 | 57.6 / 21.2 |

3D costs the player about 18 to 20 MB on disk and 6 to 8 MB of download, and the template 15 to 18 MB and 6 to 8 MB.
Of that, Forward+ and Mobile (Vulkan, glslang) are 6 to 8 MB on disk and 3 to 4 MB of download. glTF and FBX cost the importer about 3 MB.

The player and template are built for speed. Built for size instead, the player was 36 MB but took 12% or more
longer per tick. Next to the official Godot 4.8 on Linux x86_64 (the editor program, which is what plays games when
modot has a full Godot), with the same seeded play of 600 boxes in 2D and 400 in
3D that fall and pile up (`engine/measure.py`, five runs of each, taken in turns):

| | time per tick | start | memory | end state, picture |
|---|---|---|---|---|
| player, 2D | 6.5 against 6.2 ms (+6%) | 1.0 against 1.4 s | 209 against 256 MB | the same |
| player3d, 3D | 4.1 against 4.5 ms (-7%) | 0.9 against 1.0 s | 225 against 256 MB | the same |

The computer was busy with other work while this ran (load average 26), so differences of a few percent per tick
are noise. Seven runs each at load 50 to 80 gave -11% for the player and +2% for player3d, with the same end states
and pictures, and 46 and 30 MB less memory. So the trimmed programs are as fast as the official one, within what
a busy computer can tell. Run it again on a quiet computer, and after every later cut:

```sh
python engine/measure.py --full Godot_v4.8-stable_linux.x86_64 --trimmed path/to/standalone/engine
```

On Windows and macOS they also include [ANGLE](https://chromium.googlesource.com/angle/angle),
which draws through Direct3D or Metal when the graphics driver has no usable OpenGL.

## What still works

2D nodes, physics, navigation and tile maps, UI, GDScript, shaders and visual shaders, particles, animation, every
common image, sound and font format, text in any script, TLS, ENet, WebSocket, and controllers in finished games.

With 3D, in `modot-player3d` and template3d: 3D nodes, meshes, lights, shadows, fog and `WorldEnvironment`, Godot
Physics and Jolt, 3D navigation, CSG, GridMap, and glTF loaded while the game runs. They draw with the game's own
renderer: Forward+ and Mobile through Vulkan, with SSAO, SSIL, SDFGI, VoxelGI, volumetric fog and
`RenderingDevice` for a game's own compute and drawing; Compatibility through OpenGL. Where the graphics driver has
no Vulkan, Godot falls back to OpenGL by itself. The importer brings in glTF,
FBX, and Blender files where Blender is installed.

## What doesn't

- 3D in `modot-player` and the template. modot picks the 3D programs by itself for games that use it
- the Forward+ and Mobile renderers in the 2D player and template, which draw with Compatibility (OpenGL) only.
  2D games rarely need more, and Vulkan would cost them about 10 MB
- Direct3D 12 on Windows: Vulkan does the same job there
- Metal on macOS. There Forward+ and Mobile need MoltenVK or another Vulkan loader installed; without one, Godot
  draws with OpenGL, and modot's answers name it. Metal waits for a time when every part is compiled anyway
- lightmap baking and occlusion culling
- C#, XR, WebRTC and UPnP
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
| `released.py` | Takes one program from the last release instead, when nothing it is built from changed and its attestation holds |
| `launch.py`, `try_standalone.py` | Where the standalone program starts, and its test |

[The workflow](../.github/workflows/engine.yml) builds all of it on every system for a `v*` tag, and makes a release.
A pull request that changes the engine builds Linux x86_64 only, and every system once it has the label `ready`;
a draft builds nothing, and neither does a change to these notes alone. A tag compiles everything from source,
with no cache, and the release attests every file it ships ([build provenance](https://docs.github.com/en/actions/security-for-github-actions/using-artifact-attestations)).
Elsewhere, a program whose sources (`build.sh`, `cut.sh`, the patch and its lists of options) are as at the last
release's tag is not compiled: `released.py` takes it from that release, but only when `gh attestation verify`
proves that this repository's engine workflow made that very file for that tag on GitHub's runners. The release's
`SHA256SUMS.txt` is checked too, but proves nothing alone. Anything doubtful (a changed source, no attestation, as
for releases before 0.6, a missing file, a wrong checksum, no network) means it is compiled, and the log says why:

```sh
python engine/released.py player linux-x86_64 out   # "Taken from the release, not compiled: …" or "Not taken from the release: …"
```

The tests of pull requests take their engines the same way, or else from the last good run started by hand on main.

Godot is MIT licensed. Its license and those of its parts come with every download and every built game.
