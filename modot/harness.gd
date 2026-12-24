extends SceneTree
## Runs inside the game in place of the normal main loop. The game stays frozen between
## commands and advances an exact number of ticks per command, so an agent never loses its
## place and the same inputs always give the same result.
##
## Protocol: one JSON object per line over localhost TCP, each carrying the session token.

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
var _held := {}  # actions held, and keys and mouse buttons as "key:w" and "mouse:left"
var _bindings := {}  # the game's own input map, from before real devices were unplugged
var _pointer := Vector2.ZERO  # where modot's mouse is, in pixels of the picture
var _hovered: Control  # what modot's mouse is over, since Godot only follows a mouse the system has
var _meant := {}  # names the agent used -> the action they turned out to be
var _tick_usec := PackedInt64Array()
var _last_usec := 0

var _eye: RefCounted  # only when the game was started able to draw
var _film := {}
var _profile := {}  # while profiling: samples per tick, and counts from the start
var _busy := false
var _token := ""  # every request must carry it. Read from a file, never from the command line, which anyone can list


func _initialize() -> void:
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("--modot-"):
			var pair := arg.trim_prefix("--modot-").split("=", true, 1)
			_args[pair[0]] = pair[1]
	paused = true
	_last_command_ms = Time.get_ticks_msec()
	if _args.has("check"):
		return
	if _args.has("token-file"):
		_token = FileAccess.get_file_as_string(_args["token-file"]).strip_edges()
		DirAccess.remove_absolute(_args["token-file"])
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
	if not request is Dictionary or _token.length() < 32 or request.get("token") != _token:
		_peer.disconnect_from_host()
		_peer = null
		return
	if request["cmd"] != "ping":
		_last_command_ms = Time.get_ticks_msec()
	match request["cmd"]:
		"play": _play(request)
		"feel": _reply(_feel(request.get("node", "")))
		"look": _look(request)
		"screen": _reply(_eye.screen() if _eye != null else {"error": "cannot draw"})
		"potato": _reply(_eye.go_light() if _eye != null else {"error": "cannot draw"})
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
	for event: Dictionary in _events:
		if event.has("key") and OS.find_keycode_from_string(event["key"]) == KEY_NONE:
			_reply({"error": "no key called '%s'. Use names like w, space, shift, escape, enter, up, f1" % event["key"]})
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
	_profile = _profile_start() if request.get("profile", false) else {}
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
	if _ticks_done >= _ticks_wanted or _is_over():
		_finish()
		return
	if _bot != null:
		var wanted: Dictionary = _bot.act(_contract())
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
	# Let go while the game still runs, or its own input code never hears of it.
	for held: String in _held.keys():
		if held.begins_with("key:"):
			_apply({"key": held.trim_prefix("key:"), "down": false})
		elif held.begins_with("mouse:"):
			_apply({"button": held.trim_prefix("mouse:"), "down": false})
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
	if _profile:
		result["profile"] = _profile_end()
		_profile = {}
	if _film:
		result.erase("tick_ms")  # taking pictures would distort it
		result["sheet_frames"] = _eye.film_sheet(_film["sheet"])
	_reply(result)


func _hold(action: String, down: bool) -> void:
	# A real event, not Input.action_press(): menus and buttons only react to events.
	var event := InputEventAction.new()
	event.action = action
	event.pressed = down
	Input.parse_input_event(event)
	Input.flush_buffered_events()
	if down:
		_held[action] = true
	else:
		_held.erase(action)


## Keys, mouse buttons and the pointer, as the real devices would send them. Actions bound to a key or
## a button are pressed too, as Godot would, since the bindings themselves are unplugged.
func _apply(event: Dictionary) -> void:
	var sent: InputEvent
	var name := ""
	if event.has("action"):
		_hold(event["action"], event["down"])
		return
	if event.has("key"):
		var key := InputEventKey.new()
		key.keycode = OS.find_keycode_from_string(event["key"])
		key.physical_keycode = key.keycode
		key.pressed = event["down"]
		if key.keycode < 128 and event["key"].length() == 1:
			key.unicode = event["key"].to_lower().unicode_at(0)
		name = "key:" + event["key"]
		sent = key
	elif event.has("button"):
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
	if name != "":
		if event["down"]:
			_held[name] = true
		else:
			_held.erase(name)
	if sent is InputEventMouse:
		_hover()
		sent.position = _to_window(_pointer)
		sent.global_position = sent.position
		for held: String in _held:
			if held in ["mouse:left", "mouse:right", "mouse:middle"]:
				sent.button_mask |= {"mouse:left": MOUSE_BUTTON_MASK_LEFT, "mouse:right": MOUSE_BUTTON_MASK_RIGHT,
					"mouse:middle": MOUSE_BUTTON_MASK_MIDDLE}[held]
	Input.parse_input_event(sent)
	Input.flush_buffered_events()
	if name != "":
		for action: StringName in _bindings:
			for bound: InputEvent in _bindings[action]:
				if bound.is_match(sent, false) and _held.has(String(action)) != event["down"]:
					_hold(action, event["down"])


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


## A real gamepad's stick drift releases actions the agent is holding, so physical input is
## unbound from every action, and whatever it was holding at that moment is let go. Pressing
## actions from code still works without bindings.
func _unplug_real_input() -> void:
	if _bindings.is_empty():
		for action in InputMap.get_actions():
			_bindings[action] = InputMap.action_get_events(action)
	for action in InputMap.get_actions():
		InputMap.action_erase_events(action)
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
		var target := _find(path)
		if target == null:
			return {"error": "no node '%s'" % path, "tree": _tree(current_scene, 3)}
		return _describe(target)
	var node := _contract()
	if node != null and node.has_method("modot_state"):
		return node.modot_state()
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
		var inside := dir.path_join(sub)
		# Godot skips folders with .gdignore, and folders that are projects of their own
		if sub.begins_with(".") or sub == "addons" or FileAccess.file_exists(inside.path_join(".gdignore")) \
				or FileAccess.file_exists(inside.path_join("project.godot")):
			continue
		found.append_array(_files(inside))
	return found
