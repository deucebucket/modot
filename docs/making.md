# Making a game from the command line

Everything here is done by Godot's own code, without opening its editor. Names and types are checked, and
files are saved the way the editor saves them. Scripts, shaders and JSON are plain text: write those directly.

```sh
modot new mygame && cd mygame       # a project that already runs, with a player, controls and a bot
modot start && modot play "hold right 1s"
```

### Removing the starter files

`modot new` leaves a demo: `main.tscn` (with its player), `main.gd`, `player.gd` and `modot/bot.gd`. To start from your own scene:

```sh
modot edit menu.tscn "new Control Menu"
modot project "set application/run/main_scene = res://menu.tscn"
rm main.tscn main.gd player.gd modot/bot.gd
modot unused                                      # lists files nothing uses
modot check                                       # fails if anything still points at a deleted file
```

Delete the demo's files last, once nothing of yours uses them. `modot uses <file>` lists what points at one.

## Scenes and resources

`modot edit <file.tscn or .tres> "<step>" "<step>" ...`

Steps run in order, and **the file is saved only if every step worked**. A step also fails when Godot reports an
error while doing it; Godot tells modot about its errors from version 4.5 on, so `edit` and `project` need 4.5 or
newer. An error names the step and suggests
what you may have meant. Without steps, it shows what is in the file: each node, and the properties that differ from the
defaults.

```sh
modot edit enemy.tscn \
  "new CharacterBody2D Enemy" \
  "add Sprite2D Look" \
  "set Look.texture = res://art/enemy.png" \
  "add CollisionShape2D Shape" \
  "set Shape.shape = new CircleShape2D" \
  "set Shape.shape.radius = 12" \
  "group Enemy enemies"
modot edit main.tscn "add res://enemy.tscn Foe" "set Foe.position = Vector2(400, 200)"
```

| Step | Does |
| --- | --- |
| `new Node2D Player` | Starts a file. Must come first. `--replace` allows overwriting one: put it right after the file name, before the steps, e.g. `modot edit ui.tres --replace "new Theme"` |
| `add Sprite2D Body in Arm` | Adds a node, or a scene by its `res://` path. Without `in`, it goes in the first node |
| `set Body.position = Vector2(10, 20)` | Sets a property. `set .x = ...` means the first node, or the open resource |
| `call Map.set_cell(Vector2i(0, 0), 0, Vector2i(1, 0))` | Calls a method. What it returns is in `results` |
| `rename Body Torso`, `move Body in Arm at 0`, `copy Body Body2`, `remove Body` | Node paths and animation tracks that point at a renamed or moved node are corrected |
| `connect Timer.timeout -> Player._on_timer`, `disconnect ...` | Signals. The method must exist |
| `frames run from res://art/run.png 8x1 at 12` | In a SpriteFrames: an animation from a picture with 8 columns and 1 row, at 12 frames a second. `only 0-3` uses some of them, `once` doesn't loop |
| `tiles res://art/walls.png 16x16 solid` | In a TileSet: every tile of a picture that isn't empty. `solid` gives them collision boxes |
| `paint Map 0,10 to 40,10 with 1,0` | On a TileMapLayer: fills cells with the tile in column 1, row 0. `with nothing` erases, `source 1` uses the second picture |
| `layout Menu full rect` | What the editor's anchor menu does for a Control: `full rect`, `center`, `top wide`, `bottom wide`, `left wide`, `right wide`, `hcenter wide`, `vcenter wide`, `top left`, `top right`, `bottom left`, `bottom right`, `center left`, `center top`, `center right`, `center bottom`. `set .anchors_preset = 15` does the same |
| `editable Foe` | Lets this scene change the inside of another scene in it, as "Editable Children" does |
| `group Body enemies`, `ungroup Body enemies`, `unique Body` | Groups, and `%Body` names |

**Values** are written as in GDScript: `5`, `true`, `Vector2(1, 2)`, `"text"`, `[1, 2]`. Also:

- `res://art/a.png` loads a file, and `new CircleShape2D` makes a resource inside this one
- `#ff8800` is a color
- `Center` works for a property with a list of choices, and `Timer.TIMER_PROCESS_PHYSICS` for any constant
- text for a text property needs no quotes
- inside `call`, use `res("res://a.png")`, `make("CircleShape2D")` and `node("Arm/Body")`

A resource with its own file is changed in that file, not through a scene that uses it. In the same way, the
inside of an instanced or inherited scene is changed in its own file, unless you make it `editable`.

**Nothing is lost quietly.** Godot leaves out what it can't load when it saves, such as the properties of a script with
a typo. So `edit` refuses to change a scene while anything it needs is missing or broken, and names it. Before
writing the file, it opens the result again and compares.

Godot loads the scene's scripts to do this, so their `_init` and property setters run, and so may autoloads.

### Common jobs

```sh
# A walking hero, and a level of tiles to stand on
modot edit art/hero.tres "new SpriteFrames" "frames idle from res://art/idle.png 4x1 at 6" "frames run from res://art/run.png 8x1 at 12"
modot edit art/walls.tres "new TileSet" "tiles res://art/walls.png 16x16 solid"
modot edit main.tscn "add AnimatedSprite2D Hero" "set Hero.sprite_frames = res://art/hero.tres" "set Hero.autoplay = run" \
  "add TileMapLayer Map" "set Map.tile_set = res://art/walls.tres" "paint Map 0,20 to 40,22 with 0,0"

# Sprite frames from separate pictures
modot edit art/run.tres "new SpriteFrames" 'call .add_animation("run")' \
  'call .add_frame("run", res("res://art/run1.png"))' 'call .add_frame("run", res("res://art/run2.png"))'

# A looping animation that fades a node in
modot edit fade.tres "new Animation" "set .length = 1.0" "set .loop_mode = Animation.LOOP_LINEAR" "call .add_track(0)" \
  'call .track_set_path(0, "Body:modulate:a")' "call .track_insert_key(0, 0.0, 0.0)" "call .track_insert_key(0, 1.0, 1.0)"

# A theme
modot edit ui.tres "new Theme" 'call .set_color("font_color", "Label", Color(1, 0.8, 0))'
```

### UI layout

A Control is placed by anchors, as the editor's anchor menu sets them; `layout` is that menu. A container places
the nodes inside it, so give those size flags and a smallest size instead of a layout. Text that can run long
gets `autowrap_mode` and a width, or it widens its container off the screen (`look` says `cut_off`).

```sh
# A menu over the whole screen: a background, and a column in the middle
modot edit menu.tscn "new Control Menu" "layout . full rect" \
  "add ColorRect Bg" "layout Bg full rect" "set Bg.color = #202030" \
  "add VBoxContainer Box" "set Box.custom_minimum_size = Vector2(400, 0)" "layout Box center" \
  "add Label Title in Box" "set Box/Title.text = Gem Hunter" "set Box/Title.horizontal_alignment = Center" \
  "add Label Help in Box" "set Box/Help.text = Collect every gem, then find the door." \
  "set Box/Help.autowrap_mode = Word" "set Box/Help.custom_minimum_size = Vector2(400, 0)" \
  "add Button Play in Box" "set Box/Play.text = Play" "set Box/Play.size_flags_horizontal = Control.SIZE_SHRINK_CENTER"

# A bar along the top for the score
modot edit hud.tscn "new Control Hud" "layout . full rect" "add Label Score" "layout Score top wide" \
  "set Score.horizontal_alignment = Right"
```

`center` keeps a node at its smallest size (`custom_minimum_size`, or what its contents need), so set that first.
A layout's size and place count in the window the game is shown in (`display/window/size/viewport_width` and
`viewport_height`), and follow it when that changes. `set Box.size` alone is not kept: anchors decide the size.

## Project settings, controls and autoloads

`modot project` shows what differs from Godot's defaults. With steps, it changes `project.godot`:

| Step | Does |
| --- | --- |
| `set display/window/size/viewport_width = 640` | Any setting. Unknown names are refused. Your own can go under `game/`. What is set stays in project.godot, even when it is the default; only `reset` takes it out |
| `get ...`, `reset ...` | Reads one, or puts back its default |
| `action jump key:Space pad:a mouse:left stick:left_y-` | Makes or replaces an input action. `deadzone 0.3` can follow. Keys take modifiers: `key:Ctrl+S`, `key:Shift+Alt+F`, `key:Meta+S` (also written Cmd, Command, Super or Windows) |
| `unaction jump` | Removes it |
| `bus Music -6 to Master`, `unbus Music` | Audio buses, with their volume in decibels |
| `autoload Score res://score.gd`, `unautoload Score` | Scripts and scenes that are always loaded |

## Files

| Command | Does |
| --- | --- |
| `modot move art/a.png art/hero/a.png` | Moves or renames a file or folder, and corrects every scene, resource, script and setting that names it |
| `modot uses art/a.png` | Lists what uses it: by path, by Godot's id, or by `class_name` |
| `modot unused` | Lists files nothing seems to use. It can't see paths that scripts build while running |
| `modot import` | Imports what changed now, and lists what failed. `--all` also lists what failed before |
| `modot import "art/*.png"` | Shows import settings |
| `modot import "art/*.png" mipmaps/generate=true` | Changes them and imports again |

### Icon and version

Set them in the project, and every `modot build` uses them: `modot project "set application/config/icon = \"res://icon.png\""`,
`application/config/version` and, for the file properties on Windows, `application/config/description`. The icon becomes
the Windows program's icon, the macOS app's icon, a `.desktop` file with an icon on Linux, and the web page's favicon;
the version shows in Windows file properties and in the macOS app. See the [command reference](reference.md#build).

### Games for the browser

`modot build --web` makes `builds/<name>-web/` and `builds/<name>-web.zip` (the page, `.js`, `.wasm` and `.pck`),
and loads the page in a headless browser to check that the game's first frame appears. Put the folder (or the unpacked
zip) on any web server, or try it here:

```
modot build --web
modot serve builds/mygame-web
```

It needs Godot's web export template, `web_nothreads_release.zip` for the Godot that makes the pack: install the export
templates in the editor, or unpack that one file into `~/.local/share/godot/export_templates/<version>/` (see the
[command reference](reference.md#build) for other places and for `--threads`). The default player is single-threaded, so
no special headers are needed on the server.

### Models from scripts

With [sculta](https://github.com/wrong-nebula/sculta) installed (a separate program, GPL-3.0), a model can be written
as a script instead of drawn: a `.sculta` file in the project becomes a `.glb` beside it, which scenes use like any
model. It is remade whenever the script changes, before a game starts, and `modot import` says what it made:

```
# models/crate.sculta: a crate with a lid (Z is up; sizes in metres)
crate = box(1, 1, 0.8) | bevel(vertical, 0.05) | mat("wood", color=(0.6, 0.4, 0.2))
lid = box(1.1, 1.1, 0.1, z0=0.8) | mat("lid", color=(0.5, 0.3, 0.1))
```

`res://models/crate.sculta.glb` then holds both parts. `sculta spec` describes the language. Models in formats
Godot can't import, such as `.stl` and `.3mf`, become `.glb` files the same way: on their own on Linux, where bwrap
keeps sculta to the project, and elsewhere with `modot import --trust-models`. See the
[command reference](reference.md#import).

### Art and sound from code

Simple pictures and sounds can be made by a script of the game's own, run once inside the running game with
[eval](reference.md#eval). Keep it out of the game's scenes, in `tools/`:

```gdscript
# res://tools/gen.gd: draws art/gem.png and writes sfx/gem.wav and sfx/music.wav
extends RefCounted


func run() -> String:
	DirAccess.make_dir_recursive_absolute("res://art")
	DirAccess.make_dir_recursive_absolute("res://sfx")
	var gem := Image.create_empty(16, 16, false, Image.FORMAT_RGBA8)
	for y in 16:
		for x in 16:
			if absi(x - 8) + absi(y - 8) < 7:  # a diamond, lighter at the top
				gem.set_pixel(x, y, Color.from_hsv(0.5, 0.7, 1.0 - y / 32.0))
	gem.save_png("res://art/gem.png")
	tone(880.0, 0.15, true).save_to_wav("res://sfx/gem.wav")
	tone(110.0, 2.0, false).save_to_wav("res://sfx/music.wav")
	return "made art/gem.png, sfx/gem.wav, sfx/music.wav"


## A sine tone, 16-bit mono. A one-shot fades out; a loop doesn't, so its end meets its start.
func tone(hz: float, seconds: float, fades: bool) -> AudioStreamWAV:
	var rate := 22050
	var count := int(rate * seconds)
	var data := PackedByteArray()
	data.resize(count * 2)
	for i in count:
		var level := 1.0 - float(i) / count if fades else 1.0
		data.encode_s16(i * 2, int(sin(TAU * hz * i / rate) * 12000.0 * level))
	var wav := AudioStreamWAV.new()
	wav.format = AudioStreamWAV.FORMAT_16_BITS
	wav.mix_rate = rate
	wav.data = data
	return wav
```

```sh
modot start --allow-eval
modot eval 'load("res://tools/gen.gd").new().run()'
modot import                                         # brings the new files in
modot import sfx/music.wav edit/loop_mode=2          # music loops: Forward, from loop_begin to loop_end (-1, the end)
modot start                                          # starts again with them
```

- eval's code has `tree`, the SceneTree, and `scene`, the current scene, but no `get_tree()`; a script made with
  `new()` isn't in the tree either. Pass `tree` to it when it needs one: `.run(tree)`. If it fails, Godot's
  complaint is in `errors` in the answer.
- `save_png` and `save_to_wav` write the source files. The game loads what Godot imported from them, so run
  `modot import` before using them.
- A WAV file has no loop of its own here: set it in the import, as above, or in code on the loaded stream
  (`stream.loop_mode = AudioStreamWAV.LOOP_FORWARD`). A loop sounds clean when the wave ends where it began:
  110 Hz over 2 seconds is 220 whole waves.

Files are named from the top of the project, as `art/a.png` or `res://art/a.png`. Names with `..`, and names that
lead out of the project through a link, are refused. An import note that names a file outside the project or outside
`.godot/imported` is refused too, before anything is deleted.

modot never follows a link out of the project, and won't move a link. Godot's own import does follow links, and
may write `.uid` and `.import` files where they lead, so `move`, `uses`, `unused` and `import` warn with `links_out` when
the project holds such a link.
