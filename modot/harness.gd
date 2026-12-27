extends SceneTree
## Runs inside the game in place of the normal main loop. The game stays frozen between
## commands and advances an exact number of ticks per command, so an agent never loses its
## place and the same inputs always give the same result.
##
## Protocol: one JSON object per line over localhost TCP, each carrying the session token.

const IDLE_LIMIT_MS := 15 * 60 * 1000
const WATCH_EVERY_MS := 2000  # how often the game looks whether it is still wanted
const MY_DEVICE := 77  # the device number of modot's own keyboard and mouse

var _server := TCPServer.new()
var _peer: StreamPeerTCP  # the client that last sent the right token
var _inbox := ""
var _strangers: Array[Dictionary] = []  # new connections, kept aside until they send the right token
const STRANGERS_MAX := 8
const STRANGER_WAIT_MS := 10000
const STRANGER_BYTES_MAX := 1 << 24
var _args := {}
var _announced := false
var _last_command_ms := 0
var _watched_ms := 0

var _running := false
var _ticks_done := 0
var _ticks_wanted := 0
var _events: Array = []
var _bot: RefCounted
var _bot_waited := 0  # ticks of this play when the bot had no game to play: a menu, a win or lose screen
var _held := {}  # actions held, keys and mouse buttons as "key:w" and "mouse:left", and "finger"
var _taken_over := false  # the game's keys and buttons answer only to modot's own device
var _modifiers := 0  # Shift, Ctrl, Alt and Meta, as held now, in KEY_MASK_ bits
var _pointer := Vector2.ZERO  # where modot's mouse is, in pixels of the picture
var _finger := Vector2.ZERO  # where modot's finger is, in pixels of the picture
var _hovered: Control  # what modot's mouse is over, since Godot only follows a mouse the system has
var _meant := {}  # names the agent used -> the action they turned out to be
var _tick_usec := PackedInt64Array()
var _last_usec := 0
var _until: Object  # the condition that ends play early
var _until_met := false
var _profiling := false

var _eye: RefCounted  # only when the game was started able to draw
var _film := {}
var _profile := {}  # while profiling: samples per tick, and counts from the start
var _busy := false
var _root_looked_at: Node  # the scene root last checked for modot_ methods, and whether it has any
var _root_joins := false
var _token := ""  # every request must carry it. Read from a file, never from the command line, which anyone can list
var _code_allowed := false  # eval, debug and play --until run any code, so they are off unless modot was told otherwise
var _evaluating: Object  # eval's code, while it waits
var _eval_frames := 0
var _eval_limit := 0
var _sound_players := {}  # every audio player that joined the tree, by its id, to hear what plays
var _sound_players_found := false
var _playbacks := {}  # player id -> its playback last seen: play() makes a new one, so each start counts once
var _unheard_ends := {}  # player id -> true while its sound plays and has been noted: one that ends unnoted is noted then
var _heard := {}  # while a command runs: each kind of sound that played


func _initialize() -> void:
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("--modot-"):
			var pair := arg.trim_prefix("--modot-").split("=", true, 1)
			_args[pair[0]] = pair[1]
	_code_allowed = _args.get("allow-eval", "") == "on"
	paused = true
	if EngineDebugger.is_active() and not _code_allowed:
		push_error("modot: " + CODE_OFF)  # Godot's debugger runs any code it is given, too
		quit(1)
		return
	_last_command_ms = Time.get_ticks_msec()
	if _args.has("check"):
		return
	if _args.has("token-file"):
		_token = FileAccess.get_file_as_string(_args["token-file"]).strip_edges()
		DirAccess.remove_absolute(_args["token-file"])
	node_added.connect(_noticed)
	if DisplayServer.get_name() == "headless":
		_size_window()
	if _args.has("draw"):
		_eye = load(get_script().resource_path.get_base_dir().path_join("eye.gd")).new()
		_eye.tree = self
		if _args["draw"] == "window":  # stay out of the way of whoever is at the screen
			root.unfocusable = true
	var error := _server.listen(0, "127.0.0.1")
	if error != OK:
		push_error("modot: cannot listen: %s" % error_string(error))
		quit(1)
		return
	var scene: String = _args.get("scene", ProjectSettings.get_setting("application/run/main_scene"))
	if scene == "":
		push_error("The project has no main scene. Set it: modot project \"set application/run/main_scene = res://main.tscn\"")
		quit(1)
	elif change_scene_to_file(scene) != OK:
		quit(1)


func _physics_process(_delta: float) -> bool:
	if _args.has("check"):
		_check_scripts()
		_hush()
		return true
	var unwanted := _unwanted()
	if unwanted != "":
		print("modot: the game ends itself: " + unwanted)
		return true
	if _running:
		_advance()
		return false
	if _busy:
		if _evaluating != null:
			_eval_frames += 1
			if _eval_frames > _eval_limit:
				_give_up()
		OS.delay_msec(2)  # waiting for eval's code or for drawing: keep the CPU free
		return false
	if not _announced and current_scene != null:
		_announced = true
		var ready_file := FileAccess.open(_args["ready"], FileAccess.WRITE)
		ready_file.store_string(str(_server.get_local_port()))
	_listen()
	if not _running:
		OS.delay_msec(2)  # idle: keep the CPU free
	return Time.get_ticks_msec() - _last_command_ms > IDLE_LIMIT_MS


## Why the game should end by itself, or "". A game outlives the command that started it, on purpose, so a game
## whose session or project is gone, or whose starter asked for it, must not be left running with nobody to stop it.
func _unwanted() -> String:
	var now := Time.get_ticks_msec()
	if _args.has("max-time") and now > float(_args["max-time"]) * 1000.0:
		return "its --max-time of %s s is over" % _args["max-time"]
	if now - _watched_ms < WATCH_EVERY_MS:
		return ""
	_watched_ms = now
	if _args.has("ready") and not DirAccess.dir_exists_absolute(_args["ready"].get_base_dir()):
		return "its session folder is gone"
	if not FileAccess.file_exists(ProjectSettings.globalize_path("res://project.godot")):
		return "its project is gone"
	if _args.has("end-with") and not _alive(int(_args["end-with"])):
		return "the program it was to end with has ended"
	return ""


## OS.is_process_running only knows the game's own children, so this asks the system.
func _alive(pid: int) -> bool:
	if DirAccess.dir_exists_absolute("/proc/self"):
		return DirAccess.dir_exists_absolute("/proc/%d" % pid)
	if OS.get_name() == "Windows":
		var out := []
		OS.execute("tasklist", ["/FI", "PID eq %d" % pid, "/NH", "/FO", "CSV"], out)
		return ("\"%d\"" % pid) in "".join(out)
	return OS.execute("kill", ["-0", str(pid)]) == 0


func _listen() -> void:
	while _server.is_connection_available():
		var peer := _server.take_connection()
		# It only listens on 127.0.0.1, so nothing from another computer should get here. If anything does, it is
		# refused before it can send a word.
		if peer.get_connected_host() != "127.0.0.1":
			peer.disconnect_from_host()
			continue
		_strangers.append({"peer": peer, "inbox": "", "since": Time.get_ticks_msec()})
		if _strangers.size() > STRANGERS_MAX:
			_strangers.pop_front()["peer"].disconnect_from_host()
	# A new connection takes over only once it has sent the right token, so one that says nothing, or the wrong
	# thing, can't cut off the client that is talking to the game.
	var request: Variant = null
	for stranger: Dictionary in _strangers.duplicate():
		if request != null:
			break  # one request at a time: the others wait their turn
		var line: Variant = _read_line(stranger)
		var given_up: bool = Time.get_ticks_msec() - stranger["since"] > STRANGER_WAIT_MS \
			or stranger["inbox"].length() > STRANGER_BYTES_MAX
		if line == null and not given_up and stranger["peer"].get_status() == StreamPeerTCP.STATUS_CONNECTED:
			continue
		_strangers.erase(stranger)
		var asked: Variant = JSON.parse_string(line) if line is String else null
		if asked is Dictionary and _is_token(asked.get("token")):
			_peer = stranger["peer"]
			_inbox = stranger["inbox"]
			request = asked
		else:
			stranger["peer"].disconnect_from_host()
	if request == null:
		if _peer == null:
			return
		var client := {"peer": _peer, "inbox": _inbox}
		var line: Variant = _read_line(client)
		_inbox = client["inbox"]
		if _peer.get_status() != StreamPeerTCP.STATUS_CONNECTED:
			_peer = null
			return
		if line == null:
			return
		request = JSON.parse_string(line)
		if not request is Dictionary or not _is_token(request.get("token")):
			_peer.disconnect_from_host()
			_peer = null
			return
	if not request.get("cmd") is String:
		_reply({"error": "a request needs a \"cmd\""})
		return
	if request["cmd"] != "ping":
		_last_command_ms = Time.get_ticks_msec()
	match request["cmd"]:
		"play": _play(request)
		"feel": _reply(_feel(request.get("node", "")))
		"look": _look(request)
		"screen": _reply(_eye.screen() if _eye != null else {"error": "cannot draw"})
		"potato": _reply(_eye.go_light() if _eye != null else {"error": "cannot draw"})
		"eval":
			if _code_allowed:
				_eval(request)
			else:
				_reply({"error": CODE_OFF})
		"do": _reply(_do(request["name"], request.get("args", [])))
		"ping": _reply({"ok": true})
		"quit":
			_reply({"ok": true})
			quit()
		_: _reply({"error": "unknown command"})


## The next whole line a connection sent, or null. What came after it is kept for later.
func _read_line(connection: Dictionary) -> Variant:
	var peer: StreamPeerTCP = connection["peer"]
	peer.poll()
	if peer.get_status() == StreamPeerTCP.STATUS_CONNECTED and peer.get_available_bytes() > 0:
		connection["inbox"] += peer.get_utf8_string(peer.get_available_bytes())
	if not connection["inbox"].contains("\n"):
		return null
	var line: String = connection["inbox"].get_slice("\n", 0)
	connection["inbox"] = connection["inbox"].substr(line.length() + 1)
	return line


## Every byte is looked at, whatever differs, so how long the answer takes tells nothing of how much was right.
func _is_token(given: Variant) -> bool:
	if not given is String or _token.length() < 32:
		return false
	var wanted := _token.to_utf8_buffer()
	var got := (given as String).to_utf8_buffer()
	var differs := wanted.size() ^ got.size()
	for i in wanted.size():
		differs |= wanted[i] ^ (got[i] if i < got.size() else 0)
	return differs == 0


func _reply(data: Dictionary) -> void:
	_peer.put_data((JSON.stringify(data) + "\n").to_utf8_buffer())


# --- play ---

func _play(request: Dictionary) -> void:
	if (request.get("until", "") != "" or request.get("functions", false)) and not _code_allowed:
		_reply({"error": CODE_OFF})
		return
	_take_over_input()
	_events = request.get("events", [])
	_meant = {}
	for event: Dictionary in _events:
		if event.has("key") and _keycode(event["key"]) == KEY_NONE:
			_reply({"error": "no key called '%s'. Use names like w, space, shift, escape, enter, up, f1, ctrl+s" % event["key"]})
			return
		if event.get("point") is String and not _find(event["point"]) is CanvasItem and not _is_3d(_find(event["point"])):
			_reply({"error": "nothing to point at called '%s'" % event["point"], "tree": _tree(current_scene, 3)})
			return
		if not event.has("action"):
			continue
		var action := _resolve_action(event["action"])
		if action != event["action"]:
			_meant[event["action"]] = action
		if action == "":
			_reply({"error": "no input action '%s'" % event["action"], "actions": _own_actions()})
			return
		event["action"] = action
	_bot = null
	if request.has("bot"):
		if not ResourceLoader.exists(request["bot"]):
			_reply({"error": "no bot at %s" % request["bot"]})
			return
		var script: Variant = load(request["bot"])
		if not script is Script or not script.can_instantiate():
			_reply({"error": "%s doesn't load. Its errors are in `errors`." % request["bot"]})
			return
		var bot: Variant = script.new()
		if not bot is Object or not bot.has_method("act"):
			_reply({"error": "%s has no act(state) that returns the actions to hold." % request["bot"]})
			return
		_bot = bot
	_until = null
	_until_met = false
	if request.get("until", "") != "":
		_until = _compile(request["until"], true) if not RegEx.create_from_string("\\bawait\\b").search(request["until"]) else null
		if _until == null:
			_reply({"error": "can't read the condition '%s' as GDScript that gives a value at once, without await. Write it as for eval, e.g. '$Player.position.x > 500'" % request["until"]})
			return
	_ticks_done = 0
	_bot_waited = 0
	_ticks_wanted = int(request["ticks"])
	_film = request.get("film", {})
	if _film:
		if _eye == null:
			_forget_until()
			_reply({"error": "cannot draw"})
			return
		_eye.film_start(_film["dir"])
	_tick_usec.clear()
	_last_usec = 0
	_profile = _profile_start() if request.get("profile", false) else {}
	if request.get("functions", false):
		EngineDebugger.profiler_enable("scripts", true)
		_profiling = true
	_hear_start()
	_running = true
	paused = false
	_advance()


func _advance() -> void:
	var now := Time.get_ticks_usec()
	if _last_usec > 0:
		_tick_usec.append(now - _last_usec)
	_last_usec = now
	if _film and _ticks_done % int(_film["every"]) == 0:
		_eye.film_frame()
	if _profile and _ticks_done > 0:
		_profile_sample()
	# The condition comes first, so that it counts on the very last tick too.
	_hear(_ticks_done)
	_until_met = _until != null and _until.run(self, current_scene, self)
	if _until_met or _ticks_done >= _ticks_wanted or _is_over():
		_finish()
		return
	var game := _contract() if _bot != null else null
	if _bot != null and game == null:  # nothing to play on this screen: the bot waits, holding nothing
		_bot_waited += 1
		for action: String in _held.keys():
			if not action.contains(":") and action != "finger":
				_hold(action, false)
	elif _bot != null:
		var wanted: Dictionary = _bot.act(game)
		for action: String in _held.keys():
			if not wanted.get(action, false):
				_hold(action, false)
		for action: String in wanted:
			if wanted[action] and not _held.has(action):
				_hold(action, true)
	for event: Dictionary in _events:
		if int(event["tick"]) == _ticks_done:
			_apply(event)
	_ticks_done += 1


func _finish() -> void:
	_running = false
	if _profiling:
		_profiling = false
		EngineDebugger.profiler_enable("scripts", false)
	# Let go while the game still runs, or its own input code never hears of it.
	for held: String in _held.keys():
		if held.begins_with("key:"):
			_apply({"key": held.trim_prefix("key:"), "down": false})
		elif held.begins_with("mouse:"):
			_apply({"button": held.trim_prefix("mouse:"), "down": false})
		elif held == "finger":
			_apply({"touch": true, "down": false})
		elif _held.has(held):
			_hold(held, false)
	paused = true
	_last_command_ms = Time.get_ticks_msec()
	var sorted := _tick_usec.duplicate()
	sorted.sort()
	var total := 0
	for usec in sorted:
		total += usec
	var n := maxi(sorted.size(), 1)
	var result := {
		"ticks": _ticks_done, "seconds": float(_ticks_done) / Engine.physics_ticks_per_second,
		"over": _is_over(), "state": _feel(""),
		"tick_ms": {"avg": snappedf(total / 1000.0 / n, 0.01),
			"p95": snappedf(sorted[int((n - 1) * 0.95)] / 1000.0, 0.01) if sorted else 0.0,
			"max": snappedf(sorted[-1] / 1000.0, 0.01) if sorted else 0.0},
	}
	if _meant:
		result["used"] = _meant
	if _bot != null and _bot_waited:
		result["bot_waited"] = _bot_waited
		result["bot_note"] = BOT_WAITED
	if _heard:
		result["sounds"] = _heard.values()
	if _profile:
		result["profile"] = _profile_end()
		_profile = {}
	if _until != null:
		result["until"] = _until_met
		_forget_until()
	if _film:
		result.erase("tick_ms")  # taking pictures would distort it
		result["sheet_frames"] = _eye.film_sheet(_film["sheet"])
	_reply(result)


const BOT_WAITED := ("Nothing was in the modot group, and the scene's root has no modot_ methods, so the bot had no game "
	+ "and waited for bot_waited ticks. On a menu: start in the level with --scene res://level.tscn, or press Start first "
	+ "(play \"tap ui_accept\"), then play with the bot. See fitting-a-game.md#bots.")


func _forget_until() -> void:
	if _until != null:
		_until.free()
	_until = null


func _hold(action: String, down: bool, strength := 1.0) -> void:
	# A real event, not Input.action_press(): menus and buttons only react to events.
	var event := InputEventAction.new()
	event.action = action
	event.pressed = down
	event.strength = strength if down else 0.0
	Input.parse_input_event(event)
	Input.flush_buffered_events()
	if down:
		_held[action] = true
	else:
		_held.erase(action)


## Keys, mouse buttons, the pointer and a finger, as the real devices would send them. Godot presses the
## actions bound to them itself, since they are bound to modot's device.
func _apply(event: Dictionary) -> void:
	if event.has("action"):
		_hold(event["action"], event["down"], float(event.get("strength", 1.0)))
		return
	if event.has("key"):
		_key(event["key"], event["down"])
		return
	if event.has("touch"):
		_touch(event)
		return
	var sent: InputEvent
	var name := ""
	if event.has("button"):
		var button := InputEventMouseButton.new()
		button.button_index = {"left": MOUSE_BUTTON_LEFT, "right": MOUSE_BUTTON_RIGHT, "middle": MOUSE_BUTTON_MIDDLE,
			"wheel_up": MOUSE_BUTTON_WHEEL_UP, "wheel_down": MOUSE_BUTTON_WHEEL_DOWN,
			"wheel_left": MOUSE_BUTTON_WHEEL_LEFT, "wheel_right": MOUSE_BUTTON_WHEEL_RIGHT}[event["button"]]
		button.pressed = event["down"]
		if event["down"]:
			button.factor = 1.0
		name = "mouse:" + event["button"]
		sent = button
	elif event.has("text"):
		for down in [true, false]:
			var typed := InputEventKey.new()
			typed.device = MY_DEVICE
			typed.unicode = event["text"].unicode_at(0)
			typed.keycode = OS.find_keycode_from_string(event["text"].to_upper())
			typed.pressed = down
			Input.parse_input_event(typed)
		Input.flush_buffered_events()
		return
	else:
		var motion := InputEventMouseMotion.new()
		var to: Vector2 = _pointer + Vector2(event["move"][0], event["move"][1]) if event.has("move") \
			else _place(event["point"])
		motion.relative = _to_window(to) - _to_window(_pointer)
		motion.screen_relative = motion.relative
		motion.velocity = motion.relative * Engine.physics_ticks_per_second
		motion.screen_velocity = motion.velocity
		_pointer = to
		sent = motion
	# The system's pointer is never moved: that would send mouse movements of its own, at times nobody chose.
	if name != "":
		if event["down"]:
			_held[name] = true
		else:
			_held.erase(name)
	_hover()
	sent.device = MY_DEVICE
	sent.position = _to_window(_pointer)
	sent.global_position = sent.position
	for held: String in _held:
		if held in ["mouse:left", "mouse:right", "mouse:middle"]:
			sent.button_mask |= {"mouse:left": MOUSE_BUTTON_MASK_LEFT, "mouse:right": MOUSE_BUTTON_MASK_RIGHT,
				"mouse:middle": MOUSE_BUTTON_MASK_MIDDLE}[held]
	Input.parse_input_event(sent)
	Input.flush_buffered_events()


## What Shift makes of the keys of a US keyboard.
const SHIFTED := {"1": "!", "2": "@", "3": "#", "4": "$", "5": "%", "6": "^", "7": "&", "8": "*", "9": "(", "0": ")",
	"-": "_", "=": "+", "[": "{", "]": "}", "\\": "|", ";": ":", "'": "\"", ",": "<", ".": ">", "/": "?", "`": "~"}
const MODIFIERS := [[KEY_MASK_SHIFT, KEY_SHIFT], [KEY_MASK_CTRL, KEY_CTRL], [KEY_MASK_ALT, KEY_ALT], [KEY_MASK_META, KEY_META]]


## Modifier names as people write them on any system. Godot's own names differ: Meta is Command on a Mac.
const MODIFIER_NAMES := {"shift": KEY_MASK_SHIFT, "ctrl": KEY_MASK_CTRL, "control": KEY_MASK_CTRL, "alt": KEY_MASK_ALT,
	"option": KEY_MASK_ALT, "meta": KEY_MASK_META, "cmd": KEY_MASK_META, "command": KEY_MASK_META,
	"windows": KEY_MASK_META, "super": KEY_MASK_META}


## "ctrl+shift+s" -> the key's code with its modifiers' KEY_MASK_ bits, or KEY_NONE.
func _keycode(name: String) -> int:
	var parts := name.to_lower().split("+")
	var code := 0
	for part in parts.slice(0, -1):
		if not MODIFIER_NAMES.has(part):
			return KEY_NONE
		code |= MODIFIER_NAMES[part]
	var last := parts[-1]
	var key: int = OS.find_keycode_from_string(last) & KEY_CODE_MASK
	if MODIFIER_NAMES.has(last):
		for pair: Array in MODIFIERS:
			if pair[0] == MODIFIER_NAMES[last]:
				key = pair[1]
	return code | key if key != KEY_NONE else KEY_NONE


## A key, or a combination such as ctrl+s: its modifiers go down first and up last, as fingers would press them.
func _key(name: String, down: bool) -> void:
	var code := _keycode(name)
	var keys := []
	for pair: Array in MODIFIERS:
		if code & pair[0]:
			keys.append(pair[1])
	keys.append(code & KEY_CODE_MASK)
	if not down:
		keys.reverse()
	for key: int in keys:
		_send_key(key, down)
	if down:
		_held["key:" + name] = true
	else:
		_held.erase("key:" + name)


func _send_key(code: int, down: bool) -> void:
	var key := InputEventKey.new()
	key.device = MY_DEVICE
	key.keycode = code
	key.physical_keycode = code
	key.key_label = code
	key.pressed = down
	var mask := 0
	for pair: Array in MODIFIERS:
		if pair[1] == code:
			mask = pair[0]
	var others := _modifiers & ~mask  # a modifier counts for the keys after it, not for itself
	key.shift_pressed = others & KEY_MASK_SHIFT != 0
	key.ctrl_pressed = others & KEY_MASK_CTRL != 0
	key.alt_pressed = others & KEY_MASK_ALT != 0
	key.meta_pressed = others & KEY_MASK_META != 0
	_modifiers = _modifiers | mask if down else _modifiers & ~mask
	if down and code >= 32 and code < 127 and not (key.ctrl_pressed or key.alt_pressed or key.meta_pressed):
		var letter := String.chr(code).to_lower()
		if key.shift_pressed:
			letter = SHIFTED.get(letter, letter.to_upper())
		key.unicode = letter.unicode_at(0)
	Input.parse_input_event(key)
	Input.flush_buffered_events()


## One finger on a touch screen. Godot makes a left mouse button of it too, as on a phone.
func _touch(event: Dictionary) -> void:
	var sent: InputEvent
	if event.has("move"):
		var drag := InputEventScreenDrag.new()
		var to := _finger + Vector2(event["move"][0], event["move"][1])
		drag.relative = _to_window(to) - _to_window(_finger)
		drag.screen_relative = drag.relative
		drag.velocity = drag.relative * Engine.physics_ticks_per_second
		drag.screen_velocity = drag.velocity
		_finger = to
		sent = drag
	else:
		if event["down"]:
			_finger = _place(event["point"])
			_held["finger"] = true
		else:
			_held.erase("finger")
		var touch := InputEventScreenTouch.new()
		touch.pressed = event["down"]
		sent = touch
	_pointer = _finger  # where the mouse Godot makes of it is
	_hover()
	sent.device = MY_DEVICE
	sent.position = _to_window(_finger)
	Input.parse_input_event(sent)
	Input.flush_buffered_events()


## Buttons only react to a mouse that is over them. Godot learns that from the system's own mouse,
## which never enters the window of a game under test, so modot tells the control itself.
func _hover() -> void:
	var under := _control_at(current_scene, _pointer)
	if under == _hovered:
		return
	if is_instance_valid(_hovered):
		_hovered.notification(Control.NOTIFICATION_MOUSE_EXIT)
	_hovered = under
	if under != null:
		under.notification(Control.NOTIFICATION_MOUSE_ENTER)


## The control a click at this point would reach: the last drawn one there that takes the mouse.
func _control_at(node: Node, point: Vector2) -> Control:
	if node is CanvasItem and not node.is_visible_in_tree():
		return null
	for i in range(node.get_child_count() - 1, -1, -1):
		var found := _control_at(node.get_child(i), point)
		if found != null:
			return found
	if node is Control and node.mouse_filter != Control.MOUSE_FILTER_IGNORE:
		var area: Rect2 = _to_picture() * node.get_global_transform_with_canvas() * Rect2(Vector2.ZERO, node.size)
		if area.has_point(point):
			return node
	return null


## Without drawing Godot's window is only 64 pixels wide, so layouts squeeze, clicks land elsewhere and drag and
## drop never drops. It gets the size the game asks for, as it would on a screen.
func _size_window() -> void:
	var size := Vector2i(ProjectSettings.get_setting("display/window/size/window_width_override", 0),
		ProjectSettings.get_setting("display/window/size/window_height_override", 0))
	if size.x <= 0 or size.y <= 0:
		size = Vector2i(ProjectSettings.get_setting("display/window/size/viewport_width", 1152),
			ProjectSettings.get_setting("display/window/size/viewport_height", 648))
	root.min_size = size
	root.size = size


## From the game's screen (after its camera) to pixels of the picture, which are the pixels `look` lists places in
## and clicks are given in. The picture leaves out black bars, and is the small one when the game is drawn small and
## enlarged (stretch mode "viewport"). Worked out the same way without drawing, so places agree either way.
func _to_picture() -> Transform2D:
	var shown := root.get_visible_rect()
	var size := shown.size
	if root.content_scale_mode != Window.CONTENT_SCALE_MODE_VIEWPORT:
		size = (root.get_final_transform().basis_xform(shown.size)).abs()
	var scale := size / shown.size
	return Transform2D(0.0, scale, 0.0, -shown.position * scale)


## A point of the picture where the window has it, which is where Godot wants the mouse.
func _to_window(point: Vector2) -> Vector2:
	return root.get_final_transform() * (_to_picture().affine_inverse() * point)


## 3D types may not be named in any script here: the trimmed Godot has none, and would refuse the whole script.
func _is_3d(node: Node) -> bool:
	return node != null and node.is_class("Node3D")


## A point in pixels of the picture, given as [x, y] or as a node's name.
func _place(where: Variant) -> Vector2:
	if where is Array:
		return Vector2(where[0], where[1])
	var node := _find(where)
	var stretch := _to_picture()
	if node is Control:
		return stretch * node.get_global_transform_with_canvas() * (node.size / 2.0)
	if node is Node2D:
		return stretch * node.get_global_transform_with_canvas().origin
	if _is_3d(node) and root.call("get_camera_3d") != null:
		return stretch * root.call("get_camera_3d").unproject_position(node.global_position)
	return _pointer


## Someone at this computer may type or use the mouse, so the game's keys and buttons are bound to a device that only
## modot uses. Done once: rebinding for every key would release the actions, so typing would drop a held direction.
## Whatever was held at that moment, such as a drifting stick, is let go, and nothing else, so no play starts with an
## action just released. Controllers are hidden from the game before it starts.
func _take_over_input() -> void:
	if _taken_over:
		return
	_taken_over = true
	for action in InputMap.get_actions():
		for bound: InputEvent in InputMap.action_get_events(action):
			if bound is InputEventKey or bound is InputEventMouseButton:
				bound.device = MY_DEVICE
		if Input.is_action_pressed(action) or Input.get_action_raw_strength(action) != 0.0:
			Input.action_release(action)


## Lets an agent say "right" whether the game calls it right, move_right, paddle_right or ui_right.
func _resolve_action(action: String) -> String:
	for candidate: String in [action, "move_" + action]:
		if InputMap.has_action(candidate):
			return candidate
	var ending := InputMap.get_actions().filter(func(a: StringName) -> bool:
		return a.ends_with("_" + action) and not a.begins_with("ui_"))
	if ending.size() == 1:
		return ending[0]
	return "ui_" + action if ending.is_empty() and InputMap.has_action("ui_" + action) else ""


func _own_actions() -> Array:
	var all := InputMap.get_actions()
	var own := all.filter(func(a: StringName) -> bool: return not a.begins_with("ui_"))
	return own if own else all


# --- profile ---

const SAMPLED := {
	"physics_ms": Performance.TIME_PHYSICS_PROCESS, "process_ms": Performance.TIME_PROCESS,
	"draw_calls": Performance.RENDER_TOTAL_DRAW_CALLS_IN_FRAME, "objects_drawn": Performance.RENDER_TOTAL_OBJECTS_IN_FRAME,
	"primitives": Performance.RENDER_TOTAL_PRIMITIVES_IN_FRAME,
}
const COUNTED := {
	"nodes": Performance.OBJECT_NODE_COUNT, "orphan_nodes": Performance.OBJECT_ORPHAN_NODE_COUNT,
	"objects": Performance.OBJECT_COUNT, "resources": Performance.OBJECT_RESOURCE_COUNT,
	"memory_mb": Performance.MEMORY_STATIC, "video_memory_mb": Performance.RENDER_VIDEO_MEM_USED,
}


## Draws every tick while profiling, so frame times are real. Play is otherwise drawn only on demand.
func _profile_start() -> Dictionary:
	var profile := {"samples": {}, "start": _counts()}
	for key: String in SAMPLED:
		profile["samples"][key] = PackedFloat64Array()
	if _eye != null:
		profile["samples"]["frame_cpu_ms"] = PackedFloat64Array()
		profile["samples"]["frame_gpu_ms"] = PackedFloat64Array()
		RenderingServer.viewport_set_measure_render_time(root.get_viewport_rid(), true)
		RenderingServer.render_loop_enabled = true
	return profile


func _profile_sample() -> void:
	var samples: Dictionary = _profile["samples"]
	for key: String in SAMPLED:
		var value := Performance.get_monitor(SAMPLED[key])
		samples[key].append(value * 1000.0 if key.ends_with("_ms") else value)
	if samples.has("frame_cpu_ms"):
		samples["frame_cpu_ms"].append(RenderingServer.viewport_get_measured_render_time_cpu(root.get_viewport_rid())
			+ RenderingServer.get_frame_setup_time_cpu())
		samples["frame_gpu_ms"].append(RenderingServer.viewport_get_measured_render_time_gpu(root.get_viewport_rid()))


func _profile_end() -> Dictionary:
	if _eye != null:
		RenderingServer.render_loop_enabled = false
		RenderingServer.viewport_set_measure_render_time(root.get_viewport_rid(), false)
	var result := {}
	for key: String in _profile["samples"]:
		var values: PackedFloat64Array = _profile["samples"][key]
		if values.is_empty():
			continue
		var sorted := values.duplicate()
		sorted.sort()
		var total := 0.0
		for value in sorted:
			total += value
		result[key] = {"avg": snappedf(total / sorted.size(), 0.01), "p95": snappedf(sorted[int((sorted.size() - 1) * 0.95)], 0.01),
			"max": snappedf(sorted[-1], 0.01)}
	var end := _counts()
	for key: String in end:
		result[key] = {"start": _profile["start"][key], "end": end[key]}
	result["most_nodes"] = _most_nodes()
	var slowest := []
	for i in _tick_usec.size():
		slowest.append([_tick_usec[i], i + 1])
	slowest.sort()
	slowest.reverse()
	result["slowest_ticks"] = slowest.slice(0, 3).map(func(pair: Array) -> Dictionary:
		return {"tick": pair[1], "ms": snappedf(pair[0] / 1000.0, 0.01)})
	if _eye == null:
		result["note"] = "Not drawn, so there are no frame times. Start with --draw hidden --renderer project, or --draw window."
	elif _eye.screen()["software"]:
		result["note"] = ("Drawn by the processor (%s), not a graphics card, so frames are much slower than players see. "
			+ "Start with --draw hidden --renderer project, or --draw window.") % _eye.screen()["adapter"]
	return result


func _counts() -> Dictionary:
	var counts := {}
	for key: String in COUNTED:
		var value := Performance.get_monitor(COUNTED[key])
		counts[key] = snappedf(value / 1048576.0, 0.1) if key.ends_with("_mb") else int(value)
	return counts


## The kinds of node there are most of, which is where to look when frames are slow.
func _most_nodes() -> Dictionary:
	var kinds := {}
	var stack: Array[Node] = [root]
	while stack:
		var node: Node = stack.pop_back()
		kinds[node.get_class()] = kinds.get(node.get_class(), 0) + 1
		stack.append_array(node.get_children())
	var names := kinds.keys()
	names.sort_custom(func(a: String, b: String) -> bool: return kinds[a] > kinds[b] or kinds[a] == kinds[b] and a < b)
	var most := {}
	for name: String in names.slice(0, 5):
		most[name] = kinds[name]
	return most


# --- eval ---

const SNIPPET := """extends Object
var _modot
func node(path):
	return _modot._find(path)
func _value(value):
	return "a freed object" if typeof(value) == TYPE_OBJECT and not is_instance_valid(value) else value
func run(modot, scene, tree):
	_modot = modot
	var game = modot._contract()
	var root = tree.root
%s
"""
const CODE_OFF := "eval, debug and play --until run any code, so they need it switched on: modot start --allow-eval, or MODOT_ALLOW_EVAL=1"

## Words after which % starts a name, as in "return %Health", rather than taking a remainder.
const KEYWORDS := ["return", "if", "elif", "else", "while", "for", "in", "and", "or", "not", "await", "match", "when"]


## Any GDScript, as the body of a function that runs inside the game. The last line's value is returned, if it has one.
## Returns null when the code isn't GDScript; for a value, Godot's own complaint is then in the log.
func _compile(code: String, value_only := false) -> Object:
	if not _code_allowed:
		return null
	var lines := _shorthand(code).split("\n")
	var last := _last_statement(lines)
	if last == -1:
		return null
	var first := 0
	while lines[first].strip_edges() == "" or lines[first].strip_edges().begins_with("#"):
		first += 1
	var top := lines[first].length() - lines[first].lstrip(" \t").length()
	if lines[last].length() - lines[last].lstrip(" \t").length() != top:
		return null if value_only else _load_snippet(lines, true)  # it ends inside a block, which has no value
	# A freed object can't be awaited, or asked what it is, so it is named before it is returned. The bracket
	# closes on a line of its own, after any comment, and the statement may go on over several lines.
	var with_return := lines.duplicate()
	with_return[last] = lines[last].left(top) + "return _value(" + lines[last].substr(top)
	with_return.append(lines[last].left(top) + ")")
	if value_only:
		return _load_snippet(with_return, true)
	Engine.print_error_messages = false  # not every last line has a value, and that is no mistake
	var snippet := _load_snippet(with_return, false)
	Engine.print_error_messages = true
	return snippet if snippet != null else _load_snippet(lines, true)


func _load_snippet(lines: PackedStringArray, loud: bool) -> Object:
	var indent := "\t"
	for line in lines:
		if line.begins_with(" "):
			indent = " "  # spaces in the code: the snippet must use them too, or Godot refuses the mix
			break
		if line.begins_with("\t"):
			break
	var body := "\n".join(Array(lines).map(func(line: String) -> String: return indent + line))
	var script := GDScript.new()
	script.source_code = SNIPPET.replace("\t", indent) % body
	if script.reload() != OK:
		return null
	return script.new()


## The first line of the last statement: not a comment, and not inside brackets or a string. -1 when there is none.
func _last_statement(lines: PackedStringArray) -> int:
	var found := -1
	var depth := 0
	var quote := ""
	var joined := false  # the line before ended with \, so this one continues it
	for i in lines.size():
		var line := lines[i]
		var starts_here := depth == 0 and quote == "" and not joined
		joined = false
		var j := 0
		var code_seen := false
		while j < line.length():
			var c := line[j]
			if quote != "":
				if c == "\\":
					j += 1
				elif line.substr(j, quote.length()) == quote:
					j += quote.length() - 1
					quote = ""
			elif c == "#":
				break
			elif c == "\"" or c == "'":
				quote = c.repeat(3) if line.substr(j, 3) == c.repeat(3) else c
				j += quote.length() - 1
				code_seen = true
			elif c in "([{":
				depth += 1
				code_seen = true
			elif c in ")]}":
				depth = maxi(depth - 1, 0)
				code_seen = true
			elif c == "\\" and j == line.length() - 1:
				joined = true
			elif c != " " and c != "\t":
				code_seen = true
			j += 1
		if quote.length() == 1:
			quote = ""  # a short string ends with its line
		if starts_here and code_seen:
			found = i
	return found


## $Player, $"Name with spaces" and %Unique, as in a script on the scene's first node. Text in quotes and comments,
## such as "costs $5", is left as it is, and so is % between two values.
func _shorthand(code: String) -> String:
	var out := ""
	var i := 0
	var after_value := false  # a value ends just before here, so % would take a remainder
	while i < code.length():
		var c := code[i]
		var j := i + 1
		if c == "#":
			j = code.find("\n", i)
			j = code.length() if j == -1 else j
		elif c == "\"" or c == "'":
			var quote := c.repeat(3) if code.substr(i, 3) == c.repeat(3) else c
			j = i + quote.length()
			while j < code.length() and code.substr(j, quote.length()) != quote and not (quote.length() == 1 and code[j] == "\n"):
				j += 2 if code[j] == "\\" else 1
			j = mini(j + quote.length(), code.length())
			after_value = true
		elif c == "$" or c == "%" and not after_value:
			var name := ""
			if j < code.length() and code[j] == "\"":
				var close := code.find("\"", j + 1)
				if close != -1:
					name = code.substr(j + 1, close - j - 1)
					j = close + 1
			else:
				while j < code.length() and (_word(code[j]) or c == "$" and code[j] == "/"):
					j += 1
				name = code.substr(i + 1, j - i - 1)
			if name != "":
				out += "node(%s)" % JSON.stringify(("%" if c == "%" else "") + name)
				i = j
				after_value = true
				continue
			j = i + 1
			after_value = false
		elif _word(c):
			while j < code.length() and (_word(code[j]) or code[j] == "." and c.is_valid_int()):
				j += 1
			after_value = code.substr(i, j - i) not in KEYWORDS
		elif c in ")]}":
			after_value = true
		elif c not in " \t":
			after_value = false
		out += code.substr(i, j - i)
		i = j
	return out


func _word(letter: String) -> bool:
	return letter == "_" or letter.is_valid_int() or letter.to_lower() != letter.to_upper()


func _eval(request: Dictionary) -> void:
	var snippet := _compile(request["code"])
	if snippet == null:
		var refused := {"error": "can't read that as GDScript"}
		if RegEx.create_from_string("(?<![.\\w])(get_tree|get_node|get_viewport|get_parent|add_child)\\s*\\(").search(request["code"]):
			refused["hint"] = EVAL_NOT_A_NODE
		_reply(refused)
		return
	_busy = true
	_evaluating = snippet
	_eval_frames = 0
	_eval_limit = int(request.get("ticks", 600))
	_hear_start()
	var value: Variant = await snippet.run(self, current_scene, self)
	# When the code waits too long, it is stopped, and this is never reached.
	for _frame in 10:  # a scene change takes effect between frames: answer with the new scene, not with none
		if current_scene != null or _evaluating == null:
			break
		await process_frame
	_evaluating = null
	_busy = false
	_last_command_ms = Time.get_ticks_msec()
	var answer := {"value": _describe(value) if value is Node else _plain(value), "state": _feel("")}
	_hear(null)
	if _heard:
		answer["sounds"] = _heard.values()
	_reply(answer)
	snippet.free()


const EVAL_NOT_A_NODE := ("eval's code is not in a node, so it has no get_tree(), get_node() or add_child() of its own. "
	+ "Use tree for the SceneTree (tree.change_scene_to_file(...)), root for the window, scene for the current scene, "
	+ "and $Name or node(\"Name\") for a node in it.")


## Freeing the code's object ends its waiting for good: Godot drops a function that waits on an object that is gone.
func _give_up() -> void:
	var snippet := _evaluating
	_evaluating = null
	_busy = false
	_last_command_ms = Time.get_ticks_msec()
	_reply({"error": "the code still waited after %d ticks of game time, so it was stopped. Give it longer with --limit, or wait on something that comes" % _eval_limit})
	snippet.free()


# --- look ---

func _look(request: Dictionary) -> void:
	if _eye == null:
		_reply({"error": "cannot draw"})
		return
	_busy = true
	var target: String = request.get("node", "")
	var moved := {}
	if request.has("from"):
		moved = _move_camera(request, target)
		if moved.has("error"):
			_busy = false
			_reply(moved)
			return
	var found: Array[Dictionary] = _eye.survey(_contract())
	var focus := Rect2()
	var same := 1
	if target != "":
		var matches := found.filter(func(item: Dictionary) -> bool:
			return item["name"] == target or item["name"].get_file() == target)
		if matches.is_empty():
			_busy = false
			_reply({"error": "nothing visible is called '%s'" % target,
				"visible": _names(found).slice(0, 40)})
			return
		focus = matches[0]["rect"]
		same = matches.size()
	var marks: Variant = request.get("marks", false)
	var marked: Array[Dictionary] = []
	if marks is String or marks == true:
		marked.assign(found.filter(func(item: Dictionary) -> bool: return _is_marked(item, marks)))
	var overlay: CanvasLayer = _eye.overlay(marked) if not marked.is_empty() else null
	await process_frame  # lets new drawing reach the renderer; the game itself is paused
	await process_frame
	var image: Image = _eye.shoot()
	if overlay != null:
		overlay.queue_free()
	var result: Dictionary = _eye.report(found, image.get_size())
	if marks is String or marks == true:
		result["marked"] = marked.size()
		var unnamed := found.filter(func(item: Dictionary) -> bool: return _made_unnamed(item) and item not in marked)
		if marks is String and marked.is_empty():
			result["note"] = "--marks %s matched nothing: it takes names (Ghost, Ghost*), groups and classes, by commas." % marks
		elif not marks is String and unnamed:
			result["unmarked"] = {"count": unnamed.size(), "why": "made in code without a name, like %s. Name them, or mark them by class or group: --marks %s" % [unnamed[0]["name"].get_file(), unnamed[0]["type"]]}
	if not moved.is_empty():
		_eye.put_camera_back(moved)
		result["camera"] = moved["used"]
	if target != "":
		var part: Dictionary = _eye.crop(image, focus)
		if part.is_empty():
			_busy = false
			_reply({"error": "'%s' is off screen" % target, "rect": _eye.plain(focus), "size": result["size"]})
			return
		image = part["image"]
		result["crop"] = part["crop"]
		result["zoom"] = part["zoom"]
		if same > 1:
			result["note"] = "%d things have this name. This is the first." % same
	image.save_png(request["path"])
	result["image"] = request["path"]
	if request.get("beside", "") != "":
		var reference := Image.load_from_file(request["beside"])
		if reference == null or reference.is_empty():
			_busy = false
			_reply({"error": "can't read the picture %s. Use a PNG, JPG or WebP file." % request["beside"]})
			return
		var both: String = request["path"].get_basename() + "-beside.png"
		_eye.side_by_side(image, reference).save_png(both)
		result["beside"] = {"image": both, "shot": _eye.light(image), "reference": _eye.light(reference)}
	_last_command_ms = Time.get_ticks_msec()
	_busy = false
	_reply(result)


## Which things --marks boxes. Alone: all but the nodes made in code without a name, which a level of hundreds of
## tiles is full of. With names: what has one of those names (* matches any letters), groups or classes.
func _is_marked(item: Dictionary, marks: Variant) -> bool:
	if not marks is String:
		return not _made_unnamed(item)
	var name: String = item["name"]
	var node: Node = current_scene.get_node_or_null(NodePath(name)) if item["type"] != "mark" and current_scene != null else null
	var script: Variant = node.get_script() if node != null else null
	for term: String in marks.split(",", false):
		term = term.strip_edges()
		if term == "":
			continue
		if name == term or name.get_file().match(term):
			return true
		if node != null and (node.is_in_group(term) or node.is_class(term)
				or script is Script and script.get_global_name() == StringName(term)):
			return true
	return false


## A node added in code without a name gets one like @Sprite2D@534 from Godot.
func _made_unnamed(item: Dictionary) -> bool:
	return item["type"] != "mark" and item["name"].get_file().begins_with("@")


## `from` and `at` are [x, y, z] in the game's 3D world; `at` can also be a 3D node. Without `at`, a named node
## is looked at, and otherwise the camera keeps facing the way the game's camera does.
func _move_camera(request: Dictionary, target: String) -> Dictionary:
	var from: Array = request["from"]
	var at: Variant = request.get("at", target if target != "" else null)
	if at is String:
		var node := _find(at)
		var place: Variant = node.get("global_position") if node != null else null
		if not place is Vector3:
			return {"error": "no 3D node '%s' to look at" % at, "tree": _tree(current_scene, 3)}
		at = place
	elif at is Array:
		at = Vector3(at[0], at[1], at[2])
	return _eye.move_camera(Vector3(from[0], from[1], from[2]), at)


func _names(found: Array) -> Array:
	var seen := {}
	for item: Dictionary in found:
		seen[item["name"]] = true
	return seen.keys()


# --- feel / do ---

## A game joins in by adding one node to the "modot" group with any of:
## modot_state() -> Dictionary, modot_over() -> bool, and modot_<name>(...) for custom actions.
## Without such a node, the running scene's root counts when it has modot_ methods of its own.
func _contract() -> Node:
	var node := get_first_node_in_group("modot")
	if node != null or current_scene == null:
		return node
	if current_scene != _root_looked_at:  # get_method_list is slow, and this runs every tick
		_root_looked_at = current_scene
		_root_joins = current_scene.get_method_list().any(func(m: Dictionary) -> bool: return m["name"].begins_with("modot_"))
	return current_scene if _root_joins else null


func _is_over() -> bool:
	var node := _contract()
	return node != null and node.has_method("modot_over") and node.modot_over()


func _feel(path: String) -> Dictionary:
	if path != "":
		var target := _find(path)
		if target == null:
			return {"error": "no node '%s'" % path, "tree": _tree(current_scene, 3)}
		return _describe(target)
	var node := _contract()
	if node != null and node.has_method("modot_state"):
		return node.modot_state()
	if current_scene == null:
		return {"scene": null, "tree": []}  # between two scenes
	return {"scene": current_scene.scene_file_path, "tree": _tree(current_scene, 3)}


func _find(path: String) -> Node:
	var target := current_scene.get_node_or_null(path)
	if target == null:
		target = root.get_node_or_null(path)
	if target == null:
		target = current_scene.find_child(path, true, false)
	return target


func _describe(node: Node) -> Dictionary:
	var info := {"node": str(node.get_path()), "type": node.get_class()}
	for property in ["position", "rotation", "velocity", "visible", "text"]:
		if property in node:
			info[property] = _plain(node.get(property))
	for property in node.get_property_list():
		if property["usage"] & PROPERTY_USAGE_SCRIPT_VARIABLE:
			info[property["name"]] = _plain(node.get(property["name"]))
	if node.get_child_count() > 0:
		info["children"] = _tree(node, 1)
	return info


func _plain(value: Variant) -> Variant:
	match typeof(value):
		TYPE_NIL, TYPE_BOOL, TYPE_INT:
			return value
		TYPE_FLOAT:
			return value if is_finite(value) else str(value)  # inf and nan are not JSON
		TYPE_VECTOR2:
			return [_plain(snappedf(value.x, 0.01)), _plain(snappedf(value.y, 0.01))]
	if typeof(value) >= TYPE_ARRAY and value.size() > 12:
		return "%d items" % value.size()
	return str(value).left(400)


func _tree(node: Node, depth: int) -> Array:
	var names := []
	for child in node.get_children().slice(0, 30):
		var label := "%s (%s)" % [child.name, child.get_class()]
		if depth > 1 and child.get_child_count() > 0:
			names.append({label: _tree(child, depth - 1)})
		else:
			names.append(label)
	return names


func _do(action: String, args: Array) -> Dictionary:
	var node := _contract()
	var method := "modot_" + action
	if node == null or not node.has_method(method) or action in ["state", "over", "marks"]:
		var known := []
		if node != null:
			for entry in node.get_method_list():
				if entry["name"].begins_with("modot_") and entry["name"] not in ["modot_state", "modot_over", "modot_marks"]:
					known.append(entry["name"].trim_prefix("modot_"))
		var answer := {"error": "game has no action '%s'" % action, "actions": known}
		if node == null:
			answer["hint"] = "Put the node with modot_ functions in the group \"modot\", or make it the scene's root."
		return answer
	for entry in node.get_method_list():
		if entry["name"] == method:
			var most: int = entry["args"].size()
			var least: int = most - entry["default_args"].size()
			if args.size() < least or args.size() > most:
				return {"error": "'%s' takes %s, not %d" % [action, "%d arguments" % most if least == most else "%d to %d arguments" % [least, most], args.size()],
					"arguments": entry["args"].map(func(a: Dictionary) -> String: return a["name"])}
	_hear_start()
	var answer := {"result": _plain(node.callv(method, args)), "state": _feel("")}
	_hear(null)
	if _heard:
		answer["sounds"] = _heard.values()
	return answer


# --- hearing ---

const SILENT_DB := -60.0  # quieter than this, nobody hears it over a game


func _noticed(node: Node) -> void:
	if not (node.is_class("AudioStreamPlayer") or node.is_class("AudioStreamPlayer2D") or node.is_class("AudioStreamPlayer3D")):
		return
	if not _sound_players.has(node.get_instance_id()):
		_sound_players[node.get_instance_id()] = node
		# A short sound can start and end between two looks, when a tick takes longer than the sound itself.
		node.connect("finished", _sound_ended.bind(node.get_instance_id()))


func _sound_ended(id: int) -> void:
	if not _unheard_ends.erase(id) and is_instance_id_valid(id) and (_running or _busy):
		_note_sound(instance_from_id(id), _ticks_done if _running else null)


## Begins a command's list of sounds with those already playing, such as music started before it.
func _hear_start() -> void:
	if not _sound_players_found:  # autoloads join before modot listens
		_sound_players_found = true
		for type: String in ["AudioStreamPlayer", "AudioStreamPlayer2D", "AudioStreamPlayer3D"]:
			for player: Node in root.find_children("*", type, true, false):
				_noticed(player)
	_heard = {}
	_playbacks = {}
	_unheard_ends = {}
	_hear("before")


## Notes each sound that began since the last time: `tick` is the tick of play it was first heard at.
func _hear(tick: Variant) -> void:
	for id: int in _sound_players.keys():
		if not is_instance_id_valid(id):  # a one-shot's player is often freed when it ends
			_sound_players.erase(id)
			_playbacks.erase(id)
			continue
		var player: Node = _sound_players[id]
		if player.stream == null or not player.has_stream_playback():
			_playbacks.erase(id)
			_unheard_ends.erase(id)
			continue
		var playback: AudioStreamPlayback = player.get_stream_playback()
		if _playbacks.get(id, 0) == playback.get_instance_id():
			continue
		_playbacks[id] = playback.get_instance_id()
		_unheard_ends[id] = true
		if tick is String and not playback.is_playing():
			continue  # it ended, and the paused game hasn't let go of it yet
		_note_sound(player, tick)


func _note_sound(player: Node, tick: Variant) -> void:
	var stream: AudioStream = player.stream
	var name := stream.resource_path if stream.resource_path != "" else stream.get_class()
	var key := "%s|%s|%s" % [name, player.bus, player.volume_db]
	if _heard.has(key):
		_heard[key]["times"] += 1
		return
	var sound := {"stream": name, "node": str(root.get_path_to(player)), "bus": str(player.bus),
		"volume_db": snappedf(player.volume_db, 0.1), "looped": _loops(stream), "times": 1}
	if tick is String:
		sound["already"] = true
	elif tick != null:
		sound["tick"] = tick
	var level: Variant = _level_db(player)
	if level is String:
		sound["silent"] = level
	elif level > 0.0:
		sound["loud"] = "%+.1f dB after its buses: above 0 dB it can clip" % level
	_heard[key] = sound


func _loops(stream: AudioStream) -> bool:
	if stream.is_class("AudioStreamWAV"):
		return int(stream.get("loop_mode")) != 0
	return bool(stream.get("loop")) if "loop" in stream else false


## How loud a player is after its buses, in dB, or why it can't be heard at all. stream_paused can't tell: Godot sets
## it for every player while modot holds the game paused between commands.
func _level_db(player: Node) -> Variant:
	if player.volume_db <= SILENT_DB:
		return "its volume_db is %.1f" % player.volume_db
	var level: float = player.volume_db
	var bus := maxi(AudioServer.get_bus_index(player.bus), 0)
	for _hop in AudioServer.bus_count:
		if AudioServer.is_bus_mute(bus):
			return "the bus %s is muted" % AudioServer.get_bus_name(bus)
		level += AudioServer.get_bus_volume_db(bus)
		if bus == 0:
			break
		bus = maxi(AudioServer.get_bus_index(AudioServer.get_bus_send(bus)), 0)
	if level <= SILENT_DB:
		return "%.1f dB after its buses" % level
	return level


# --- check ---

## A sound still playing when Godot quits keeps its file in use, and Godot counts it in an ERROR line at exit. A game's
## autoload may start music, so its sounds are stopped first, and the audio thread gets the moment it needs to let
## them go: one mix fades a sound out, the next frees it. Half a second at most.
func _hush() -> void:
	var players := []  # paused ones too, which the harness's are: they don't count as playing, yet hold their sound
	for type: String in ["AudioStreamPlayer", "AudioStreamPlayer2D", "AudioStreamPlayer3D"]:
		for player: Node in root.find_children("*", type, true, false):
			if player.stream != null:
				players.append(player)
	if players.is_empty():
		return
	for player: Node in players:
		player.stop()
	var began := Time.get_ticks_usec()
	for _mix in 2:
		var asked := Time.get_ticks_usec()
		while Time.get_ticks_usec() - began < 500000 \
				and Time.get_ticks_usec() - int(AudioServer.get_time_since_last_mix() * 1000000.0) <= asked:
			OS.delay_msec(2)


func _check_scripts() -> void:
	var bad := []
	var total := 0
	var quiet := []
	for path in _files("res://"):
		total += 1
		var resource := load(path)
		if resource == null or (resource is GDScript and not resource.can_instantiate()):
			bad.append(path)
		elif resource is PackedScene:
			quiet.append_array(_quiet_players(path, resource.get_state()))
	for bus in AudioServer.bus_count:
		var why := "muted" if AudioServer.is_bus_mute(bus) else "at %.1f dB" % AudioServer.get_bus_volume_db(bus) \
				if AudioServer.get_bus_volume_db(bus) <= SILENT_DB else ""
		if why != "":
			quiet.append({"bus": AudioServer.get_bus_name(bus), "silent": "the bus is %s in the bus layout" % why})
	var report := {"checked": total, "broken": bad}
	if quiet:
		report["quiet_sounds"] = quiet
	var out := FileAccess.open(_args["check"], FileAccess.WRITE)
	out.store_string(JSON.stringify(report))


## Sound players in a scene file that nobody would hear, or that play on a bus that doesn't exist.
func _quiet_players(path: String, state: SceneState) -> Array:
	var found := []
	for i in state.get_node_count():
		if state.get_node_type(i) not in [&"AudioStreamPlayer", &"AudioStreamPlayer2D", &"AudioStreamPlayer3D"]:
			continue
		var values := {"volume_db": 0.0, "bus": &"Master"}
		for j in state.get_node_property_count(i):
			values[state.get_node_property_name(i, j)] = state.get_node_property_value(i, j)
		var entry := {"scene": path, "node": str(state.get_node_path(i)).trim_prefix("./")}
		if float(values["volume_db"]) <= SILENT_DB:
			entry["silent"] = "its volume_db is %.1f" % values["volume_db"]
		elif AudioServer.get_bus_index(values["bus"]) == -1:
			entry["no_bus"] = "there is no bus '%s', so it plays on Master" % values["bus"]
		else:
			continue
		found.append(entry)
	return found


func _files(dir: String) -> Array:
	var found := []
	for file in DirAccess.get_files_at(dir):
		if file.get_extension() in ["gd", "tscn"]:
			found.append(dir.path_join(file))
	for sub in DirAccess.get_directories_at(dir):
		var inside := dir.path_join(sub)
		# Godot skips folders with .gdignore, and folders that are projects of their own
		if sub.begins_with(".") or sub == "addons" or FileAccess.file_exists(inside.path_join(".gdignore")) \
				or FileAccess.file_exists(inside.path_join("project.godot")):
			continue
		found.append_array(_files(inside))
	return found
