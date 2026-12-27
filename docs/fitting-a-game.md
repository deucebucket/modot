# Fitting a game

`check`, `play` with inputs and `feel <node>` work on any Godot 4 project, but `play` can't say what
`changed` until the game reports its state. These additions are
optional, and each unlocks more. None of them affects normal play.

## State and actions

Add **one** node to the `modot` group, usually the main scene's root, and give it any of these. When no
node is in the group, the root of the running scene counts if it has `modot_` methods, so a scene started
with `modot start --scene` works without joining:

```gdscript
func _ready() -> void:
	add_to_group("modot")

## What `feel` and `play` report. Top-level numbers are what `try` and `curve` compare.
func modot_state() -> Dictionary:
	return {"phase": phase, "time": time, "score": score, "damage_taken": damage_taken}

## True once the run has ended, so `play` stops there.
func modot_over() -> bool:
	return phase in ["won", "lost"]

## Any other modot_ method becomes a command: modot do give_coins 50
func modot_give_coins(amount: int) -> void:
	coins += amount
```

Good state is small and answers "how is it going?". Running totals, such as damage taken, are more
useful than a momentary value, such as current health. `phase` is optional but special: `try` and
`curve` use it to say how runs ended.

## Marks

`look` finds sprites, UI and hitboxes by itself. If your game draws things in code, or keeps many
objects without a node each, tell it where they are. Positions are the center, in world coordinates:

```gdscript
func modot_marks() -> Array:
	return enemies.map(func(e): return {"name": e.kind, "position": e.position, "size": Vector2(16, 16)})
```

## Bots

A bot is a script with one method, called every tick with the node from the `modot` group (never with
`null`: with nothing to play, it waits). It returns the input actions to hold:

```gdscript
# res://modot/bot.gd
extends RefCounted

func act(game: Node) -> Dictionary:
	return {"move_right": game.player.position.x < game.goal.position.x}
```

For an action that needs a fresh press each time, return `true` on one tick and leave it out on
the next. Several bots of different skill say much more than one. A useful set:

- **idle** does nothing. If it survives, the game has no pressure.
- **sloppy** reacts slowly and chooses badly.
- **bot** plays sensibly.
- **bare** plays like `bot`, but gets nothing from upgrades. The gap shows what upgrades are worth.

### Games that start on a menu

A bot plays the node from the `modot` group. On a menu, a win or a lose screen there is usually none: the bot is
then not called, holds nothing and waits, and the answer says for how many ticks in `bot_waited`. To let it play:

- Start in the level itself. `modot start --scene res://level.tscn`, and `try` and `curve` take `--scene` too. This
  is the way for `try` and `curve`, which start a fresh game for every seed.
- Or press Start first, then hand over: `modot play "tap ui_accept, wait 0.5s"` (or `click Start`), then
  `modot play --bot --for 1m`.

When the level ends by changing to a win or lose scene, give the level a `modot_over()` that turns true just before,
so the run ends there; otherwise the bot waits on that screen for the rest of the time.

## Seeds

`try` and `curve` compare runs on the same seed, which only means something if a seed always plays
out the same way:

```gdscript
var rng := RandomNumberGenerator.new()

func _ready() -> void:
	rng.randomize()
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("--seed="):
			rng.seed = arg.trim_prefix("--seed=").to_int()
```

- Use this `rng` for everything that affects play. `randf()`, `randi()`, `shuffle()` and
  `pick_random()` use a different one.
- Put gameplay in `_physics_process`, not `_process`, and don't use the real clock.
- When `--seed=` is present, don't load or write the player's save file.

To test it, run this twice. Everything except `tick_ms` should match.

```sh
modot start --seed 5 && modot play --bot --for 1m
```

## Tests

`modot test` runs every script in `res://tests` that extends `SceneTree`. Call `quit()` when all is
well and `quit(1)` when it isn't. What it prints is shown when it fails. A `## modot:` line holds
the arguments it needs, and `# modot: limit 15m` sets its own time limit, for a test that takes much longer
than the others. It wins over `modot test --limit`, which stays the limit of the rest. A helper or a
reproduction script kept in `res://tests` that extends `SceneTree` but isn't a test gets a line
`# modot: not a test`: `modot test` then lists it under `skipped` and runs it only when it is named.

Each test, and each game `modot start` starts, has a fresh, empty user:// of its own (`--keep-user-data` and
`--user-data DIR` change that). On macOS this is done by pointing HOME at a fresh folder for the game alone, so
whatever the game reads from `~` there, such as fonts or ssh settings kept in the home folder, it doesn't find.

```gdscript
# res://tests/coins.gd
extends SceneTree
## modot: --seed=5

func _initialize() -> void:
	change_scene_to_file("res://main.tscn")
	while current_scene == null:
		await process_frame
	current_scene.modot_give_coins(50)
	var right: bool = current_scene.coins == 50
	print("coins: %d" % current_scene.coins)
	quit(0 if right else 1)
```

Tests run headless: nothing is drawn, and what only the renderer keeps reads back empty. A
`MultiMesh` answers `get_instance_transform()` with a zero transform, and meshes Godot imported can
give no arrays. So a test checks the numbers the game itself keeps (where it put things, how many
there are), not what the renderer holds. To check what is drawn, run the game the way it draws:
`modot start --allow-eval`, then `modot eval` reads those values for real, `modot look` lists what is
seen and where, and `modot play --until '<condition>'` plays until it is so.

## Balance in JSON

`try` can change anything in a `.json` file. Give list entries an `id`, so a path reads
`data/weapons.json:shotgun.damage` rather than `data/weapons.json:3.damage`.

A complete small example is in [tests/game](../tests/game).
