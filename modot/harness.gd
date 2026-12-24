extends SceneTree
## Runs inside the game in place of the normal main loop. The game stays frozen between
## commands and advances an exact number of ticks per command, so an agent never loses its
## place and the same inputs always give the same result.
##
## Protocol: one JSON object per line over localhost TCP, each carrying the session token.

const MY_DEVICE := 77
const IDLE_LIMIT_MS := 15 * 60 * 1000

var _server := TCPServer.new()
var _peer: StreamPeerTCP
var _inbox := ""
var _args := {}
var _announced := false
var _last_command_ms := 0

var _running := false
var _ticks_done := 0
var _ticks_wanted := 0
var _events: Array = []
var _bot: RefCounted
var _held := {}
var _meant := {}  # names the agent used -> the action they turned out to be
var _tick_usec := PackedInt64Array()
var _last_usec := 0

var _eye: RefCounted  # only when the game was started able to draw
var _film := {}
var _profiling := false
var _before := {}
var _surveyor: RefCounted
var _busy := false

var _inputs: RefCounted
var _mouse := Vector2.ZERO
var _buttons := 0
var _until: Object
var _problem := {}  # why playing had to stop


func _initialize() -> void:
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("--modot-"):
			var pair := arg.trim_prefix("--modot-").split("=", true, 1)
			_args[pair[0]] = pair[1]
	paused = true
	_last_command_ms = Time.get_ticks_msec()
	if _args.has("check"):
		return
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
		return true
	if _running:
		_advance()
		return false
	if _busy:
		return false
	if not _announced and current_scene != null:
		_announced = true
		var ready_file := FileAccess.open(_args["ready"], FileAccess.WRITE)
		ready_file.store_string(str(_server.get_local_port()))
	_listen()
	if not _running:
		OS.delay_msec(2)  # idle: keep the CPU free
	return Time.get_ticks_msec() - _last_command_ms > IDLE_LIMIT_MS


func _listen() -> void:
	if _server.is_connection_available():
		_peer = _server.take_connection()
		_inbox = ""
	if _peer == null:
		return
	_peer.poll()
	if _peer.get_status() != StreamPeerTCP.STATUS_CONNECTED:
		_peer = null
		return
	var waiting := _peer.get_available_bytes()
	if waiting > 0:
		_inbox += _peer.get_utf8_string(waiting)
	if not _inbox.contains("\n"):
		return
	var line := _inbox.get_slice("\n", 0)
	_inbox = ""
	var request: Variant = JSON.parse_string(line)
	if not request is Dictionary or request.get("token") != _args["token"]:
		_peer.disconnect_from_host()
		_peer = null
		return
	if request["cmd"] != "ping":
		_last_command_ms = Time.get_ticks_msec()
	match request["cmd"]:
		"play": _play(request)
		"feel": _reply(_feel(request.get("node", "")))
		"look": _look(request)
		"eval": _eval(request["code"])
		"do": _reply(_do(request["name"], request.get("args", [])))
		"ping": _reply({"ok": true})
		"quit":
			_reply({"ok": true})
			quit()
		_: _reply({"error": "unknown command"})


func _reply(data: Dictionary) -> void:
	_peer.put_data((JSON.stringify(data) + "\n").to_utf8_buffer())


# --- play ---

func _play(request: Dictionary) -> void:
	_unplug_real_input()
	_events = request.get("events", [])
	_meant = {}
	_problem = {}
	_until = null
	if request.get("until"):
		_until = _compile(request["until"])
		if _until == null:
			_reply({"error": "Can't read the condition '%s'." % request["until"]})
			return
	for event: Dictionary in _events:
		if not event.has("action"):
			continue
		if ":" in event["action"]:
			if _read_input(event["action"].trim_suffix("*2")) == null:
				_reply({"error": _inputs.problem, "kinds": _inputs.kinds()})
				return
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
		var script: Variant = load(request["bot"])
		if script == null:
			_reply({"error": "no bot at %s" % request["bot"]})
			return
		_bot = script.new()
	_ticks_done = 0
	_ticks_wanted = int(request["ticks"])
	_film = request.get("film", {})
	if _film:
		if _eye == null:
			_reply({"error": "cannot draw"})
			return
		_eye.film_start(_film["dir"])
	_tick_usec.clear()
	_last_usec = 0
	_before = _numbers()
	if request.get("profile", false):
		EngineDebugger.profiler_enable("scripts", true)
		_profiling = true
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
	if _ticks_done >= _ticks_wanted or _is_over() or _problem or _until != null and _until.run(self, current_scene, self):
		_finish()
		return
	if _bot != null:
		var wanted: Dictionary = _bot.act(_contract())
		for action: String in _held.keys():
			if not wanted.get(action, false):
				_hold(action, false)
		if wanted.has("point"):
			_point(wanted["point"])
		for action: String in wanted:
			if action != "point" and wanted[action] and _held.get(action) != float(wanted[action]):
				_hold(action, true, float(wanted[action]))
	for event: Dictionary in _events:
		if int(event["tick"]) == _ticks_done:
			_send(event)
	_ticks_done += 1


func _finish() -> void:
	_running = false
	if _profiling:
		_profiling = false
		EngineDebugger.profiler_enable("scripts", false)
	paused = true
	for action: String in _held.keys():
		_hold(action, false)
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
	if _until != null:
		result["until"] = _ticks_done < _ticks_wanted and not _is_over() and not _problem
	var after := _numbers()
	result["numbers"] = {}
	for name: String in after:
		result["numbers"][name] = [_before[name], after[name]]
	if _problem:
		result = {"seconds": result["seconds"], "state": result["state"]}
		result.merge(_problem)
	if _film:
		result.erase("tick_ms")  # taking pictures would distort it
		result["sheet_frames"] = _eye.film_sheet(_film["sheet"])
	_reply(result)


func _numbers() -> Dictionary:
	return {"nodes": int(Performance.get_monitor(Performance.OBJECT_NODE_COUNT)),
		"orphan_nodes": int(Performance.get_monitor(Performance.OBJECT_ORPHAN_NODE_COUNT)),
		"objects": int(Performance.get_monitor(Performance.OBJECT_COUNT)),
		"memory_mb": snappedf(Performance.get_monitor(Performance.MEMORY_STATIC) / 1048576.0, 0.1),
		"draw_calls": int(Performance.get_monitor(Performance.RENDER_TOTAL_DRAW_CALLS_IN_FRAME))}


## One planned input. Positions are pixels of the picture `look` takes; names are looked up at that moment.
func _send(event: Dictionary) -> void:
	if event.has("action"):
		_hold(event["action"], event["down"], event.get("strength", 1.0))
	elif event.has("text"):
		for letter: String in event["text"]:
			for down: bool in [true, false]:
				var key := InputEventKey.new()
				key.unicode = letter.unicode_at(0)
				key.keycode = OS.find_keycode_from_string(letter.to_upper())
				key.pressed = down
				_raw(key)
	elif event.has("scroll"):
		for down: bool in [true, false]:
			_button("mouse:wheel_" + event["scroll"], down)
	elif event.has("touch"):
		var at := _place(event)
		if _problem:
			return
		var in_window := root.get_final_transform() * at
		if event["touch"] == "move":
			var drag := InputEventScreenDrag.new()
			drag.position = in_window
			drag.relative = in_window - _mouse
			_raw(drag)
		else:
			var touch := InputEventScreenTouch.new()
			touch.position = in_window
			touch.pressed = event["touch"] == "down"
			_raw(touch)
		_mouse = in_window
	else:
		var at := _place(event)
		if not _problem:
			_point(at)


func _place(event: Dictionary) -> Vector2:
	var ends := []
	for end: Variant in [event["at"], event.get("from")]:
		if end is Array:
			ends.append(Vector2(end[0], end[1]))
		elif end is String:
			var rect := _find_on_screen(end)
			if _problem:
				return Vector2.ZERO
			ends.append(rect.get_center())
	var at: Vector2 = ends[1].lerp(ends[0], event["part"]) if ends.size() > 1 else ends[0]
	return _get_eye().to_picture().affine_inverse() * at


## Knows where things are even in a game that can't draw.
func _get_eye() -> RefCounted:
	if _surveyor == null:
		_surveyor = load(get_script().resource_path.get_base_dir().path_join("eye.gd")).new()
		_surveyor.tree = self
	return _surveyor


func _find_on_screen(name: String) -> Rect2:
	var found: Array[Dictionary] = _get_eye().survey(_contract())
	for item in found:
		if item["name"] == name or item["name"].get_file() == name or item.get("text", "") == name:
			return item["rect"]
	_problem = {"error": "Nothing visible is called '%s'." % name, "visible": _names(found).slice(0, 40)}
	return Rect2()


## Takes a place in the game's own screen coordinates, as get_global_mouse_position() gives without a camera.
func _point(place: Vector2) -> void:
	var at := root.get_final_transform() * place
	var motion := InputEventMouseMotion.new()
	motion.position = at
	motion.global_position = at
	motion.relative = at - _mouse
	motion.button_mask = _buttons
	_mouse = at
	# Drawing on a display of its own, so this can't take the mouse from anyone. Games that ask where the
	# mouse is, instead of waiting for events, are told by the display.
	if _args.get("draw") == "hidden" and OS.get_name() == "Linux":
		root.warp_mouse(place)
	_raw(motion)


func _read_input(text: String) -> InputEvent:
	if _inputs == null:
		_inputs = load(get_script().resource_path.get_base_dir().path_join("inputs.gd")).new()
	return _inputs.read(text)


func _button(name: String, down: bool, strength := 1.0, twice := false) -> void:
	var event := _read_input(name)
	if event is InputEventJoypadMotion:
		event.axis_value = event.axis_value * strength if down else 0.0
	else:
		event.pressed = down
	if event is InputEventKey:
		event.keycode = event.physical_keycode
		if down and event.keycode < 128 and not event.ctrl_pressed and not event.alt_pressed and not event.meta_pressed:
			event.unicode = event.keycode if event.shift_pressed else String.chr(event.keycode).to_lower().unicode_at(0)
	if event is InputEventMouseButton:
		if event.button_index <= 3:
			var bit: int = 1 << (event.button_index - 1)
			_buttons = _buttons | bit if down else _buttons & ~bit
		event.position = _mouse
		event.global_position = _mouse
		event.button_mask = _buttons
		event.double_click = twice and down
	_raw(event)


## Real keys and mice are other devices than this one, and have nothing bound to them any more.
func _raw(event: InputEvent) -> void:
	event.device = 0 if event is InputEventJoypadButton or event is InputEventJoypadMotion else MY_DEVICE
	Input.parse_input_event(event)
	Input.flush_buffered_events()


func _hold(action: String, down: bool, strength := 1.0) -> void:
	if down:
		_held[action] = strength
	else:
		_held.erase(action)
	if ":" in action:
		_button(action.trim_suffix("*2"), down, strength, action.ends_with("*2"))  # the second of a double click
		return
	# A real event, not Input.action_press(): menus and buttons only react to events.
	var event := InputEventAction.new()
	event.action = action
	event.pressed = down
	event.strength = strength if down else 0.0
	Input.parse_input_event(event)
	Input.flush_buffered_events()


## Someone may be typing or moving the mouse on this computer, so the game's keys and buttons are bound to a
## device that only modot uses, and whatever was held at that moment is let go. Controllers are hidden from the
## game before it starts. Repeated for every play, because a game can change its own keys.
func _unplug_real_input() -> void:
	for action in InputMap.get_actions():
		Input.action_release(action)
		var bound := InputMap.action_get_events(action)
		if bound.all(func(e: InputEvent) -> bool: return e.device == MY_DEVICE or not (e is InputEventKey or e is InputEventMouse)):
			continue
		InputMap.action_erase_events(action)
		for event: InputEvent in bound:
			var mine := event.duplicate()
			if mine is InputEventKey or mine is InputEventMouse:
				mine.device = MY_DEVICE
			InputMap.action_add_event(action, mine)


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


# --- eval ---

const SNIPPET := """extends RefCounted
var _modot
func node(path):
	return _modot._node(path)
func run(modot, scene, tree):
	_modot = modot
	var game = modot._contract()
	var root = tree.root
%s
"""
const NOT_VALUES := ["var ", "const ", "if ", "for ", "while ", "match ", "return", "pass", "print", "push_", "assert", "seed(", "randomize", "elif ", "else"]


## Any GDScript, run inside the game. The last line's value is the answer.
func _compile(code: String) -> Object:
	# $Player/Gun and %Bar work as in a script on the scene's first node.
	var short := RegEx.create_from_string("(?<![\\w\"'%])[$]([\\w/]+|\"[^\"]+\")|(?<![\\w\"')\\]%] )(?<![\\w\"')\\]%])%([A-Za-z_]\\w*)")
	var out := ""
	var at := 0
	for found in short.search_all(code):
		var name := found.get_string(1).trim_prefix("\"").trim_suffix("\"") if found.get_string(1) else "%" + found.get_string(2)
		out += code.substr(at, found.get_start() - at) + "node(\"%s\")" % name
		at = found.get_end()
	var lines := (out + code.substr(at)).split("\n")
	var last := lines[-1]
	var assigns := RegEx.create_from_string("(?<![=!<>])([-+*/%&|^]|<<|>>|\\*\\*)?=(?!=)").search(RegEx.create_from_string("\"[^\"]*\"|'[^']*'|\\([^()]*\\)").sub(last, "", true))
	if last == last.strip_edges() and assigns == null and not NOT_VALUES.any(func(w: String) -> bool: return last.begins_with(w)):
		lines[-1] = "return " + last
	var script := GDScript.new()
	script.source_code = SNIPPET % "\n".join(Array(lines).map(func(l: String) -> String: return "\t" + l))
	return script.new() if script.reload() == OK else null


func _eval(code: String) -> void:
	var snippet := _compile(code)
	if snippet == null:
		_reply({"error": "Can't read that as GDScript."})
		return
	_busy = true
	var value: Variant = await snippet.run(self, current_scene, self)
	_busy = false
	_last_command_ms = Time.get_ticks_msec()
	_reply({"value": _describe(value) if value is Node else _plain(value), "state": _feel("")})


func _node(path: String) -> Node:
	for from: Node in [current_scene, root]:
		var found := from.get_node_or_null(path)
		if found != null:
			return found
	return current_scene.find_child(path, true, false)


# --- look ---

func _look(request: Dictionary) -> void:
	if _eye == null:
		_reply({"error": "cannot draw"})
		return
	_busy = true
	var found: Array[Dictionary] = _eye.survey(_contract())
	var target: String = request.get("node", "")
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
	var overlay: CanvasLayer = _eye.overlay(found) if request.get("marks", false) else null
	await process_frame  # lets new drawing reach the renderer; the game itself is paused
	await process_frame
	var image: Image = _eye.shoot()
	if overlay != null:
		overlay.queue_free()
	var result: Dictionary = _eye.report(found, image.get_size())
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
	_last_command_ms = Time.get_ticks_msec()
	_busy = false
	_reply(result)


func _names(found: Array) -> Array:
	var seen := {}
	for item: Dictionary in found:
		seen[item["name"]] = true
	return seen.keys()


# --- feel / do ---

## A game joins in by adding one node to the "modot" group with any of:
## modot_state() -> Dictionary, modot_over() -> bool, and modot_<name>(...) for custom actions.
func _contract() -> Node:
	return get_first_node_in_group("modot")


func _is_over() -> bool:
	var node := _contract()
	return node != null and node.has_method("modot_over") and node.modot_over()


func _feel(path: String) -> Dictionary:
	if path != "":
		var target := _node(path)
		if target == null:
			return {"error": "no node '%s'" % path, "tree": _tree(current_scene, 3)}
		return _describe(target)
	var node := _contract()
	if node != null and node.has_method("modot_state"):
		return node.modot_state()
	return {"scene": current_scene.scene_file_path, "tree": _tree(current_scene, 3)}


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
		TYPE_NIL, TYPE_BOOL, TYPE_INT, TYPE_FLOAT:
			return value
		TYPE_VECTOR2:
			return [snappedf(value.x, 0.01), snappedf(value.y, 0.01)]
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
		return {"error": "game has no action '%s'" % action, "actions": known}
	for entry in node.get_method_list():
		if entry["name"] == method:
			var most: int = entry["args"].size()
			var least: int = most - entry["default_args"].size()
			if args.size() < least or args.size() > most:
				return {"error": "'%s' takes %s, not %d" % [action, "%d arguments" % most if least == most else "%d to %d arguments" % [least, most], args.size()],
					"arguments": entry["args"].map(func(a: Dictionary) -> String: return a["name"])}
	return {"result": _plain(node.callv(method, args)), "state": _feel("")}


# --- check ---

func _check_scripts() -> void:
	var bad := []
	var total := 0
	for path in _files("res://"):
		total += 1
		var resource := load(path)
		if resource == null or (resource is GDScript and not resource.can_instantiate()):
			bad.append(path)
	var out := FileAccess.open(_args["check"], FileAccess.WRITE)
	out.store_string(JSON.stringify({"checked": total, "broken": bad}))


func _files(dir: String) -> Array:
	var found := []
	for file in DirAccess.get_files_at(dir):
		if file.get_extension() in ["gd", "tscn"]:
			found.append(dir.path_join(file))
	for sub in DirAccess.get_directories_at(dir):
		if not sub.begins_with(".") and sub != "addons":
			found.append_array(_files(dir.path_join(sub)))
	return found
