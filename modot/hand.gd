extends SceneTree
## Makes and changes scenes, resources and project settings with Godot's own code, so names and types are
## checked and files are saved the way the editor saves them. Reads a request file, writes an answer file.
## Nothing is saved unless every step worked.

const ALIKE := 0.5


## Hears Godot's errors, so that a step that failed inside Godot counts as failed.
class Ear extends Logger:
	var heard := []

	func _log_error(_function: String, _file: String, _line: int, code: String, rationale: String, _notify: bool, type: int, _traces: Array[ScriptBacktrace]) -> void:
		if type != ERROR_TYPE_WARNING:
			heard.append(rationale if rationale else code)


var _ear := Ear.new()
var _base: SceneState  # the scene this one inherits
var _doubled := []  # connections that must not be saved
var _buses_changed := false
var _touched := []  # [object, property] that were set
var _settings_kept := {}  # project settings that project.godot holds, or that a step set: all of them are saved

var _path := ""
var _root: Node  # when a scene is open
var _thing: Resource  # when a resource is open
var _problem := ""
var _more := {}
var _results := []


func _initialize() -> void:
	OS.add_logger(_ear)
	var args := {}
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("--modot-"):
			var pair := arg.trim_prefix("--modot-").split("=", true, 1)
			args[pair[0]] = pair[1]
	var request: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(args["request"]))
	var answer: Dictionary = call("_" + request["job"], request)
	if _problem:
		answer = {"error": _problem}
		answer.merge(_more)
	var out := FileAccess.open(args["answer"], FileAccess.WRITE)
	out.store_string(JSON.stringify(answer))
	out.close()
	if _root != null:
		_root.free()


## Godot runs the autoloads' _ready after _initialize, so the end comes at the first frame.
func _process(_delta: float) -> bool:
	_hush()
	return true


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


func _fail(text: String, more := {}) -> void:
	if not _problem:
		_problem = text
		_more = more


# --- edit ---

func _edit(request: Dictionary) -> Dictionary:
	_path = request["file"]
	var steps: Array = request["steps"]
	var exists := FileAccess.file_exists(_path)
	var is_new: bool = steps.size() > 0 and steps[0]["do"] == "new"
	if is_new and exists and not request["replace"]:
		_fail("%s already exists. Change it without 'new', or start over with --replace." % _path)
	elif not is_new and not exists:
		_fail("No file %s. Start it with a 'new' step, such as \"new Node2D Player\"." % _path)
	elif not is_new:
		_open()
	for i in steps.size():
		if _problem:
			break
		_ear.heard.clear()
		call("_step_" + steps[i]["do"], steps[i])
		if _ear.heard:
			_fail("Godot refused this: %s" % _ear.heard[0])
		if _problem:
			_more["step"] = steps[i]["text"]
			_more["saved"] = false
	if _problem:
		return {}
	if steps.is_empty():
		return _show()
	_save()
	if _problem:
		_more["saved"] = false
		return {}
	var answer := {"saved": _path}
	if _results:
		answer["results"] = _results
	return answer


func _open() -> void:
	# Whatever Godot can't load is missing from what it saves, so nothing may be missing.
	var broken := _broken_parts(_path, {})
	if broken:
		_fail("Saving this would lose work, because parts of it are broken. Fix these first.", {"broken": broken, "saved": false})
		return
	var loaded := ResourceLoader.load(_path, "", ResourceLoader.CACHE_MODE_IGNORE)
	if loaded == null:
		_fail("Godot could not load %s." % _path)
	elif loaded is PackedScene:
		_root = loaded.instantiate(PackedScene.GEN_EDIT_STATE_MAIN)
		if _root == null:
			_fail("Godot could not open the scene %s." % _path)
			return
		_base = loaded.get_state().get_base_scene_state()
		var lost := _lost(loaded.get_state())
		if lost:
			_fail("Saving this would lose work, because Godot can't use parts of it. Fix or remove these first.", {"broken": lost, "saved": false})
	else:
		_thing = loaded


func _save() -> void:
	var saved: Resource = _thing
	if _root != null:
		saved = PackedScene.new()
		var wanted := _shape(_root)
		for one: Array in _doubled:
			if is_instance_valid(one[0]) and one[2].is_valid() and one[0].is_connected(one[1], one[2]):
				one[0].disconnect(one[1], one[2])
		var packed: Error = saved.pack(_root)
		if packed != OK:
			_fail("Could not pack the scene: %s" % error_string(packed))
			return
		var forgotten := _forgotten(saved, wanted)
		if forgotten:
			_fail("Godot would not keep all of this, so nothing was saved.", {"not_kept": forgotten})
			return
	# Outside its editor Godot leaves out the file's id, which other files and settings may use to find it.
	var id := _own_id()
	DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(_path.get_base_dir()))
	var error := ResourceSaver.save(saved, _path)
	if error != OK:
		_fail("Could not save %s: %s" % [_path, error_string(error)])
		return
	ResourceSaver.set_uid(_path, id if id != ResourceUID.INVALID_ID else ResourceUID.create_id())


func _own_id() -> int:
	if FileAccess.file_exists(_path):
		if _path.get_extension() in ["scn", "res"]:
			return ResourceLoader.get_resource_uid(_path)
		var written := RegEx.create_from_string("uid=\"(uid://\\w+)\"").search(FileAccess.open(_path, FileAccess.READ).get_line())
		if written != null:
			return ResourceUID.text_to_id(written.get_string(1))
	return ResourceUID.INVALID_ID


## Files this one needs that are missing or don't load, and theirs.
func _broken_parts(path: String, seen: Dictionary) -> Array:
	var broken := []
	for entry in ResourceLoader.get_dependencies(path):
		var needed := entry.get_slice("::", 2) if entry.contains("::") else entry
		if entry.begins_with("uid://"):
			var id := ResourceUID.text_to_id(entry.get_slice("::", 0))
			if ResourceUID.has_id(id):
				needed = ResourceUID.get_id_path(id)
		if seen.has(needed):
			continue
		seen[needed] = true
		if not ResourceLoader.exists(needed):
			broken.append("%s is missing (needed by %s)" % [needed, path])
			continue
		var part := load(needed)
		if part == null or part is Script and not (part.can_instantiate() or part.is_abstract()):
			broken.append("%s does not load (needed by %s)" % [needed, path])
		elif needed.get_extension() in ["tscn", "tres", "scn", "res"]:
			broken.append_array(_broken_parts(needed, seen))
	return broken


## What the file says that did not make it into the opened scene.
func _lost(state: SceneState) -> Array:
	var lost := []
	for i in state.get_node_count():
		var path := state.get_node_path(i)
		var node := _root.get_node_or_null(path)
		if node == null:
			lost.append("node %s" % path)
			continue
		for p in state.get_node_property_count(i):
			var name := state.get_node_property_name(i, p)
			if not name in node and not str(name).begins_with("metadata/"):
				lost.append("%s.%s: there is no such property" % [path, name])
	for c in state.get_connection_count():
		var from := _root.get_node_or_null(state.get_connection_source(c))
		if from == null or not from.has_signal(state.get_connection_signal(c)):
			lost.append("connection from %s.%s" % [state.get_connection_source(c), state.get_connection_signal(c)])
	return lost


## Opens what is about to be saved and compares it with what was asked for.
func _forgotten(scene: PackedScene, here: Dictionary) -> Array:
	var copy := scene.instantiate(PackedScene.GEN_EDIT_STATE_MAIN)
	if copy == null:
		return ["the scene could not be opened again"]
	var gone := []
	var there := _shape(copy)
	for line: String in here:
		if not there.has(line):
			gone.append(line)
	for line: String in there:
		if not here.has(line):
			gone.append("left over: " + line)
	for one: Array in _touched:
		if one[0] is Node and is_instance_valid(one[0]) and _root.is_ancestor_of(one[0]):
			var path := _root.get_path_to(one[0])
			var other := copy.get_node_or_null(path)
			if other != null and not _same(one[0].get(one[1]), other.get(one[1])):
				gone.append("%s.%s" % [path, one[1]])
	copy.free()
	return gone


## Every node, group and connection, as lines that can be compared.
func _shape(top: Node) -> Dictionary:
	var lines := {}
	var nodes: Array[Node] = [top]
	while nodes:
		var node: Node = nodes.pop_back()
		var path := str(top.get_path_to(node))
		lines["node %s (%s)" % [path, node.get_class()]] = true
		for group in node.get_groups():
			if not str(group).begins_with("_"):
				lines["%s in group %s" % [path, group]] = true
		for info in node.get_signal_list():
			for link in node.get_signal_connection_list(info["name"]):
				var target: Object = link["callable"].get_object()
				if link["flags"] & CONNECT_PERSIST and target is Node and (target == top or top.is_ancestor_of(target)):
					lines["connection %s.%s -> %s.%s" % [path, info["name"], top.get_path_to(target), link["callable"].get_method()]] = true
		nodes.append_array(node.get_children())
	return lines


## Whether two values say the same, when nodes and resources in them are different copies.
func _same(a: Variant, b: Variant, depth := 0) -> bool:
	if a is Node and b is Node:
		return a.name == b.name
	if a is Resource and b is Resource:
		var file_a: String = "" if a.resource_path.contains("::") else a.resource_path  # "x.tscn::1" is inside a file
		var file_b: String = "" if b.resource_path.contains("::") else b.resource_path
		if file_a != "" or file_b != "":  # a file of its own: the same file
			return file_a == file_b
		if a.get_class() != b.get_class() or _script_of(a) != _script_of(b):
			return false
		if depth > 8:  # resources that hold each other
			return true
		for info in a.get_property_list():  # made here: the same settings
			if info["usage"] & PROPERTY_USAGE_STORAGE and info["name"] not in ["resource_path", "resource_name", "script"] \
					and not _same(a.get(info["name"]), b.get(info["name"]), depth + 1):
				return false
		return true
	if a is Object or b is Object:
		return (a == null) == (b == null)
	if a is Array and b is Array:
		return a.size() == b.size() and range(a.size()).all(func(i: int) -> bool: return _same(a[i], b[i], depth + 1))
	var numbers := [TYPE_BOOL, TYPE_INT, TYPE_FLOAT]
	if typeof(a) != typeof(b) and not (typeof(a) in numbers and typeof(b) in numbers):
		return str(a) == str(b)  # a String and a NodePath, for example
	return a == b


func _script_of(thing: Object) -> String:
	var script: Script = thing.get_script()
	return script.resource_path if script != null else ""


func _step_new(step: Dictionary) -> void:
	var made := _make(step["type"])
	if _problem:
		return
	if made is Node:
		if _path.get_extension() not in ["tscn", "scn"]:
			made.free()
			_fail("%s is a node, so its file must end in .tscn." % step["type"])
			return
		_root = made
		_root.name = step["name"] if step["name"] else _path.get_file().get_basename().to_pascal_case()
	elif made is Resource:
		if _path.get_extension() in ["tscn", "scn"]:
			_fail("%s is a resource, so its file must end in .tres." % step["type"])
			return
		_thing = made
	else:
		_fail("%s can't be saved as a file." % step["type"])


func _step_add(step: Dictionary) -> void:
	var parent := _kept_node(step["in"])
	if parent == null:
		return
	var made: Object
	if step["type"].begins_with("res://"):
		var scene := _load(step["type"])
		if scene is PackedScene:
			if step["type"] == _path:
				_fail("A scene can't contain itself.")
				return
			made = scene.instantiate(PackedScene.GEN_EDIT_STATE_INSTANCE)
		elif not _problem:
			_fail("%s is not a scene." % step["type"])
	else:
		made = _make(step["type"])
	if _problem:
		return
	if not made is Node:
		_fail("%s is not a node. To make one inside a property: \"set Shape.shape = new RectangleShape2D\"." % step["type"])
		return
	if step["name"]:
		made.name = step["name"]
	elif not step["type"].begins_with("res://"):
		made.name = step["type"]
	if parent.has_node(NodePath(str(made.name))):
		var taken := str(made.name)
		made.free()
		_fail("There is already a '%s' there. Give another name." % taken)
		return
	parent.add_child(made)
	made.owner = _root


func _step_remove(step: Dictionary) -> void:
	var node := _own_node(step["node"])
	if node == null:
		return
	if node == _root:
		_fail("The scene's first node can't be removed.")
		return
	node.get_parent().remove_child(node)
	node.free()


func _step_rename(step: Dictionary) -> void:
	var node := _own_node(step["node"])
	if node == null:
		return
	if node != _root and node.get_parent().has_node(NodePath(step["name"])):
		_fail("There is already a '%s' there." % step["name"])
		return
	var paths := _paths_to_nodes()
	node.name = step["name"]
	_repair(paths)


func _step_move(step: Dictionary) -> void:
	var node := _own_node(step["node"])
	if node == null:
		return
	var parent: Node = _node(step["in"]) if step["in"] != null else node.get_parent()
	if parent == null:
		if not _problem:
			_fail("The scene's first node can't be moved.")
		return
	if node == _root or node == parent or node.is_ancestor_of(parent):
		_fail("Can't move '%s' there." % step["node"])
		return
	if parent != node.get_parent():
		if parent.has_node(NodePath(node.name)):
			_fail("There is already a '%s' there." % node.name)
			return
		var paths := _paths_to_nodes()
		var owned := _owned(node)
		node.get_parent().remove_child(node)
		parent.add_child(node)
		for one: Node in owned:
			one.owner = _root
		_repair(paths)
	if step["at"] != null:
		parent.move_child(node, int(step["at"]))


func _step_copy(step: Dictionary) -> void:
	var node := _own_node(step["node"])
	if node == null:
		return
	if node == _root:
		_fail("The scene's first node can't be copied into itself.")
		return
	if node.get_parent().has_node(NodePath(step["name"])):
		_fail("There is already a '%s' there." % step["name"])
		return
	var owned := _owned(node).map(func(one: Node) -> NodePath: return node.get_path_to(one))
	var twin := node.duplicate(Node.DUPLICATE_SIGNALS | Node.DUPLICATE_GROUPS | Node.DUPLICATE_SCRIPTS | Node.DUPLICATE_USE_INSTANTIATION)
	twin.name = step["name"]
	node.get_parent().add_child(twin)
	_note_doubled(twin)
	if _root.is_editable_instance(node):  # Godot 4.6 already copies this; said here so no version can drop it
		_root.set_editable_instance(twin, true)
	for path: NodePath in owned:
		if twin.has_node(path):
			twin.get_node(path).owner = _root


## Godot can't tell that a copy's connections came with the scene it is made of, and would save them a second time.
func _note_doubled(twin: Node) -> void:
	var nodes: Array[Node] = [twin]
	while nodes:
		var node: Node = nodes.pop_back()
		nodes.append_array(node.get_children())
		if not node.scene_file_path:
			continue
		var state: SceneState = load(node.scene_file_path).get_state()
		while state != null:
			for i in state.get_connection_count():
				var from := node.get_node_or_null(state.get_connection_source(i))
				var to := node.get_node_or_null(state.get_connection_target(i))
				if from != null and to != null:
					_doubled.append([from, state.get_connection_signal(i), Callable(to, state.get_connection_method(i))])
			state = state.get_base_scene_state()


func _step_editable(step: Dictionary) -> void:
	var node := _own_node(step["node"])
	if node == null:
		return
	if node == _root or not node.scene_file_path:
		_fail("'%s' is not another scene inside this one." % step["node"])
		return
	_root.set_editable_instance(node, true)


func _step_group(step: Dictionary) -> void:
	var node := _kept_node(step["node"])
	if node != null:
		node.add_to_group(step["group"], true)


func _step_ungroup(step: Dictionary) -> void:
	var node := _kept_node(step["node"])
	if node == null:
		return
	if not node.is_in_group(step["group"]):
		_fail("'%s' is not in that group." % step["node"], {"groups": node.get_groups()})
		return
	node.remove_from_group(step["group"])


func _step_unique(step: Dictionary) -> void:
	var node := _own_node(step["node"])
	if node != null:
		node.unique_name_in_owner = true


func _step_connect(step: Dictionary) -> void:
	var from := _kept_node(step["node"])
	var to := _node(step["to"])
	if from == null or to == null:
		return
	if not from.has_signal(step["signal"]):
		_fail("%s has no signal '%s'." % [from.get_class(), step["signal"]],
			{"signals": from.get_signal_list().map(func(s: Dictionary) -> String: return s["name"])})
		return
	if not to.has_method(step["method"]):
		_fail("'%s' has no method '%s'. Write it in its script first." % [step["to"], step["method"]])
		return
	var target := Callable(to, step["method"])
	if from.is_connected(step["signal"], target):
		_fail("That is already connected.")
		return
	from.connect(step["signal"], target, CONNECT_PERSIST)


func _step_disconnect(step: Dictionary) -> void:
	var from := _node(step["node"])
	var to := _node(step["to"])
	if from == null or to == null:
		return
	if not from.has_signal(step["signal"]) or not from.is_connected(step["signal"], Callable(to, step["method"])):
		_fail("That is not connected.")
		return
	from.disconnect(step["signal"], Callable(to, step["method"]))


func _step_set(step: Dictionary) -> void:
	var spot := _spot(step["target"])
	if spot.is_empty():
		return
	var owner: Object = spot["object"]
	var info: Dictionary = spot["info"]
	if owner is Node:
		if info["name"] in ["owner", "scene_file_path"]:
			_fail("%s decides what is saved, so it can't be set." % info["name"])
			return
		if info["name"] == "name":
			_step_rename({"node": str(_root.get_path_to(owner)), "name": step["value"].strip_edges().trim_prefix('"').trim_suffix('"')})
			return
		if _kept_node(str(_root.get_path_to(owner))) == null:
			return
	var value: Variant = _value(step["value"], info if spot["rest"].is_empty() else {}, owner)
	if _problem:
		return
	if owner is Control and info["name"] == "anchors_preset" and spot["rest"].is_empty():
		if not value is int:
			_fail("%s wants a number from 0 (top left) to 15 (full rect), not %s." % [step["target"], _describe(value)])
			return
		_lay_out(owner, value, str(owner.name))
		return
	if spot["rest"].is_empty():
		if not _fits(value, info):
			_fail("%s wants %s, not %s." % [step["target"], _type_name(info), _describe(value)])
			return
		if value is Array and info["type"] == TYPE_ARRAY or value is Dictionary and info["type"] == TYPE_DICTIONARY:
			value = _typed(value, owner.get(info["name"]), step["target"])
			if _problem:
				return
		owner.set(info["name"], value)
		_touched.append([owner, info["name"]])
		var now: Variant = owner.get(info["name"])
		if not _same(now, value) and not (now is String or now is StringName or now is NodePath) and str(now) != str(value):
			if now is Object or value is Object or now is Array or now is Dictionary:
				_fail("%s did not take that value. It wants %s." % [step["target"], _type_name(info)])
			else:  # limits and rounding are the property's own business
				_results.append("%s became %s" % [step["target"], _plain(now)])
	else:
		var path := NodePath(info["name"] + ":" + ":".join(spot["rest"]))
		var before: Variant = owner.get_indexed(path)
		if before == null:
			_fail("%s has no '%s'." % [_type_name(info), ".".join(spot["rest"])])
			return
		if typeof(before) != typeof(value) and not (before is float and value is int or before is int and value is float):
			_fail("%s wants %s, not %s." % [step["target"], type_string(typeof(before)), _describe(value)])
			return
		owner.set_indexed(path, value)
		_touched.append([owner, info["name"]])


func _step_layout(step: Dictionary) -> void:
	var node := _kept_node(step["node"])
	if node != null:
		_lay_out(node, step["preset"], step["node"])


## What the editor's anchor menu does: anchors to the preset, offsets that keep the node at its smallest size,
## and the way it grows. The menu first puts the node in anchor mode, outside which Godot ignores a preset.
func _lay_out(node: Node, preset: int, name: String) -> void:
	if not node is Control:
		_fail("%s is a %s. A layout is for a Control, a node of the UI." % [name, node.get_class()])
		return
	if node.get_parent() is Container:
		_fail("%s is inside the container %s, which places it. Set its size_flags_horizontal and size_flags_vertical, and its custom_minimum_size, instead." % [name, node.get_parent().name])
		return
	if preset < Control.PRESET_TOP_LEFT or preset > Control.PRESET_FULL_RECT:
		_fail("anchors_preset goes from 0 (top left) to 15 (full rect), not %d." % preset)
		return
	node.set("layout_mode", 1)  # anchors
	node.set("anchors_preset", preset)
	if node.get("anchors_preset") != preset:
		_fail("Godot did not lay out %s as asked: anchors_preset is %s." % [name, node.get("anchors_preset")])
		return
	for property in ["anchors_preset", "anchor_left", "anchor_top", "anchor_right", "anchor_bottom",
			"offset_left", "offset_top", "offset_right", "offset_bottom", "grow_horizontal", "grow_vertical"]:
		_touched.append([node, property])


func _step_call(step: Dictionary) -> void:
	var dot: int = step["target"].rfind(".")
	var owner: Object = _object(step["target"].left(dot))
	if owner == null:
		return
	var method: String = step["target"].substr(dot + 1)
	if not owner.has_method(method):
		var names := owner.get_method_list().map(func(m: Dictionary) -> String: return m["name"])
		_fail("%s has no method '%s'." % [owner.get_class(), method], {"alike": _alike(method, names)})
		return
	var args: Variant = _value("[%s]" % step["args"], {}, owner)
	if _problem:
		return
	for known in owner.get_method_list():
		if known["name"] == method and not known["flags"] & METHOD_FLAG_VARARG:
			var most: int = known["args"].size()
			var least: int = most - known["default_args"].size()
			if args.size() < least or args.size() > most:
				_fail("%s takes %s, not %d." % [method, "%d arguments" % most if least == most else "%d to %d arguments" % [least, most], args.size()],
					{"arguments": known["args"].map(func(a: Dictionary) -> String: return "%s: %s" % [a["name"], _type_name(a)])})
				return
			break
	var result: Variant = owner.callv(method, args)
	if result != null:
		_results.append(_plain(result))


# --- sheets, tiles and sound ---

func _picture(path: String) -> Image:
	if not ResourceLoader.exists(path, "Texture2D"):
		_fail("No picture %s." % path)
		return null
	return Image.load_from_file(ProjectSettings.globalize_path(path))


## Frames of an animation from one picture that holds them in a grid, left to right and top to bottom.
func _step_frames(step: Dictionary) -> void:
	if not _thing is SpriteFrames:
		_fail("This file is not a SpriteFrames. Start one with \"new SpriteFrames\".")
		return
	var picture := _picture(step["file"])
	if picture == null:
		return
	var columns := int(step["columns"])
	var rows := int(step["rows"])
	if columns < 1 or rows < 1 or picture.get_width() % columns or picture.get_height() % rows:
		_fail("%s is %d x %d pixels, which doesn't divide into %d x %d frames." % [step["file"], picture.get_width(), picture.get_height(), columns, rows])
		return
	var first := int(step["first"]) if step["first"] != null else 0
	var last := int(step["last"]) if step["last"] != null else columns * rows - 1
	if last >= columns * rows or first > last:
		_fail("There are only frames 0 to %d." % (columns * rows - 1))
		return
	var name: String = step["name"]
	if _thing.has_animation(name):
		_thing.clear(name)
	else:
		_thing.add_animation(name)
	_thing.set_animation_speed(name, float(step["fps"]) if step["fps"] != null else 10.0)
	_thing.set_animation_loop(name, step["once"] == null)
	var size := Vector2(picture.get_width() / columns, picture.get_height() / rows)
	for i in range(first, last + 1):
		var part := AtlasTexture.new()
		part.atlas = load(step["file"])
		part.region = Rect2(Vector2(i % columns, i / columns) * size, size)
		_thing.add_frame(name, part)
	if name != "default" and _thing.has_animation("default") and _thing.get_frame_count("default") == 0:
		_thing.remove_animation("default")  # every new SpriteFrames has this empty one
	_results.append("%s: %d frames of %d x %d" % [name, last - first + 1, size.x, size.y])


## Every tile of a picture that has something on it. "solid" gives each a full collision box.
func _step_tiles(step: Dictionary) -> void:
	if not _thing is TileSet:
		_fail("This file is not a TileSet. Start one with \"new TileSet\".")
		return
	var picture := _picture(step["file"])
	if picture == null:
		return
	if picture.is_compressed():
		picture.decompress()
	var size := Vector2i(int(step["width"]), int(step["height"]))
	var grid := Vector2i(picture.get_width() / size.x, picture.get_height() / size.y) if size.x > 0 and size.y > 0 else Vector2i.ZERO
	if grid.x < 1 or grid.y < 1:
		_fail("%s is %d x %d pixels, too small for such tiles." % [step["file"], picture.get_width(), picture.get_height()])
		return
	if _thing.get_source_count() == 0:
		_thing.tile_size = size
	elif _thing.tile_size != size:
		_fail("This tile set has tiles of %d x %d." % [_thing.tile_size.x, _thing.tile_size.y])
		return
	if step["solid"] != null and _thing.get_physics_layers_count() == 0:
		_thing.add_physics_layer()
	var source := TileSetAtlasSource.new()
	source.texture = load(step["file"])
	source.texture_region_size = size
	var number: int = _thing.add_source(source)
	var half := Vector2(size) / 2.0
	var made := 0
	for y in grid.y:
		for x in grid.x:
			if picture.get_region(Rect2i(Vector2i(x, y) * size, size)).is_invisible():
				continue
			source.create_tile(Vector2i(x, y))
			made += 1
			if step["solid"] != null:
				var tile := source.get_tile_data(Vector2i(x, y), 0)
				tile.add_collision_polygon(0)
				tile.set_collision_polygon_points(0, 0, PackedVector2Array([-half, Vector2(half.x, -half.y), half, Vector2(-half.x, half.y)]))
	_results.append("source %d: %d tiles, from 0,0 to %d,%d" % [number, made, grid.x - 1, grid.y - 1])


## Puts one tile, or none, on every cell of a rectangle.
func _step_paint(step: Dictionary) -> void:
	var map := _kept_node(step["node"])
	if map == null:
		return
	if not map is TileMapLayer or map.tile_set == null:
		_fail("'%s' is not a TileMapLayer with a tile_set." % step["node"])
		return
	var from := Vector2i(int(step["x"]), int(step["y"]))
	var to := Vector2i(int(step["x2"]), int(step["y2"])) if step["x2"] != null else from
	var area := Rect2i(from, Vector2i.ZERO).expand(to)
	if (area.size.x + 1) * (area.size.y + 1) > 250000:
		_fail("That is more than 250000 cells.")
		return
	var source := int(step["source"]) if step["source"] != null else 0
	var tile := Vector2i(-1, -1)
	if step["tx"] != null:
		tile = Vector2i(int(step["tx"]), int(step["ty"]))
		if not map.tile_set.has_source(source) or not map.tile_set.get_source(source) is TileSetAtlasSource or not map.tile_set.get_source(source).has_tile(tile):
			_fail("The tile set has no tile %d,%d in source %d." % [tile.x, tile.y, source])
			return
	for y in range(area.position.y, area.end.y + 1):
		for x in range(area.position.x, area.end.x + 1):
			if step["tx"] == null:
				map.erase_cell(Vector2i(x, y))
			else:
				map.set_cell(Vector2i(x, y), source, tile)
	_results.append("%d cells, %d used in all" % [(area.size.x + 1) * (area.size.y + 1), map.get_used_cells().size()])


func _project_bus(step: Dictionary) -> void:
	var index := AudioServer.get_bus_index(step["name"])
	if index == -1:
		AudioServer.add_bus()
		index = AudioServer.bus_count - 1
		AudioServer.set_bus_name(index, step["name"])
	if step["volume"] != null:
		AudioServer.set_bus_volume_db(index, float(step["volume"]))
	if step["to"] != null:
		if AudioServer.get_bus_index(step["to"]) == -1:
			_fail("There is no bus '%s'." % step["to"])
			return
		if AudioServer.get_bus_index(step["to"]) >= index:
			_fail("A bus can only send to one that was made before it.")
			return
		AudioServer.set_bus_send(index, step["to"])
	_buses_changed = true


func _project_unbus(step: Dictionary) -> void:
	var index := AudioServer.get_bus_index(step["name"])
	if index < 1:
		_fail("There is no bus '%s' to remove." % step["name"])
		return
	AudioServer.remove_bus(index)
	_buses_changed = true


func _save_buses() -> void:
	var path: String = ProjectSettings.get_setting("audio/buses/default_bus_layout")
	var error := ResourceSaver.save(AudioServer.generate_bus_layout(), path)
	if error != OK:
		_fail("Could not save %s: %s" % [path, error_string(error)])
	for i in AudioServer.bus_count:
		_results.append("%s: %s dB%s" % [AudioServer.get_bus_name(i), snappedf(AudioServer.get_bus_volume_db(i), 0.1), " to " + AudioServer.get_bus_send(i) if i else ""])


# --- finding things ---

func _node(path: String) -> Node:
	if _root == null:
		_fail("This file holds a resource, not nodes. Leave the node out: \"set .size = 5\".")
		return null
	if path in ["", ".", str(_root.name)]:
		return _root
	var node := _root.get_node_or_null(NodePath(path))
	if node == null:
		var all := _owned(_root).map(func(n: Node) -> String: return str(_root.get_path_to(n)))
		var same := all.filter(func(p: String) -> bool: return p.get_file() == path)
		if same.size() == 1:
			return _root.get_node(same[0])
		_fail("No node '%s'." % path, {"nodes": all.slice(0, 60)})
	return node


## Converts a plain list to the property's own kind, such as Array[String], which Godot insists on.
func _typed(value: Variant, now: Variant, target: String) -> Variant:
	if now == null or not now.is_typed():
		return value
	var made: Variant = now.duplicate()
	made.clear()
	made.assign(value)
	if made.size() != value.size() or _ear.heard:
		_ear.heard.clear()
		_fail("%s can't hold these. It wants %s." % [target, type_string(typeof(now)) + "[%s]" % _element(now)])
	return made


func _element(now: Variant) -> String:
	if now is Dictionary:
		return "%s, %s" % [type_string(now.get_typed_key_builtin()), type_string(now.get_typed_value_builtin())]
	return str(now.get_typed_class_name()) if now.get_typed_class_name() else type_string(now.get_typed_builtin())


## A node whose changes are saved in this scene. The inside of another scene is not, unless it was made editable.
func _kept_node(path: String) -> Node:
	var node := _node(path)
	if node == null or node == _root or node.owner == _root:
		return node
	if node.owner != null and _root.is_editable_instance(node.owner):
		return node
	_fail("'%s' is inside %s. Change it there for every copy, or first use the step \"editable %s\" to change only this one."
		% [path, node.owner.scene_file_path, _root.get_path_to(node.owner)])
	return null


## Nodes that come from the scene this one inherits. Godot can change them here, but not remove or rename them.
func _is_inherited(node: Node) -> bool:
	var base := _base
	var path := "./" + str(_root.get_path_to(node))
	while base != null:
		for i in base.get_node_count():
			if str(base.get_node_path(i)) == path:
				return true
		base = base.get_base_scene_state()
	return false


## A node that this scene may change the structure of: not one that belongs to an instance inside it.
func _own_node(path: String) -> Node:
	var node := _node(path)
	if node != null and node != _root and node.owner == _root and _is_inherited(node):
		_fail("'%s' comes from the scene this one inherits. Change it there." % path)
		return null
	if node != null and node != _root and node.owner != _root:
		_fail("'%s' belongs to %s. Change it there." % [path, node.owner.scene_file_path])
		return null
	return node


func _owned(from: Node) -> Array:
	var found := []
	if from == _root or from.owner == _root:
		found.append(from)
	for child in from.get_children():
		found.append_array(_owned(child))
	return found


## "Arm/Hand.material" -> the material. "" or "Arm" -> the node, or the open resource.
func _object(target: String) -> Object:
	if not target.contains("."):
		return _thing if _thing != null and target == "" else _node(target)
	var spot := _spot(target)
	if spot.is_empty():
		return null
	var value: Variant = spot["object"].get(spot["info"]["name"])
	if not spot["rest"].is_empty() or not value is Object:
		_fail("%s is empty, or not an object." % target)
		return null
	return value if _is_ours(value, target) else null


## Splits "Node.property.inner.x" into the object that holds the property, the property, and what is left.
func _spot(target: String) -> Dictionary:
	var dot := target.find(".")
	var owner: Object = _thing if _thing != null and dot == 0 else _node(target.left(dot))
	if owner == null:
		return {}
	var parts := target.substr(dot + 1).split(".")
	for i in parts.size():
		var info := _property(owner, parts[i])
		if info.is_empty():
			return {}
		var value: Variant = owner.get(info["name"])
		if i < parts.size() - 1 and info["type"] == TYPE_OBJECT:
			if value == null:
				_fail("%s has no %s yet. Make one first: \"set %s = new ...\"" % [owner.get_class(), info["name"], ".".join([target.left(dot)] + Array(parts.slice(0, i + 1)))])
				return {}
			if not _is_ours(value, target):
				return {}
			owner = value
			continue
		return {"object": owner, "info": info, "rest": Array(parts.slice(i + 1))}
	return {}


## Changing a resource that has its own file would be lost, because only the open file is saved.
func _is_ours(value: Object, target: String) -> bool:
	if value is Resource and value.resource_path and not value.resource_path.contains("::"):
		_fail("%s is kept in %s. Edit that file instead." % [target, value.resource_path])
		return false
	return true


func _property(owner: Object, name: String) -> Dictionary:
	var names := []
	for info in owner.get_property_list():
		if info["usage"] & (PROPERTY_USAGE_CATEGORY | PROPERTY_USAGE_GROUP | PROPERTY_USAGE_SUBGROUP):
			continue
		if info["name"] == name:
			return info
		names.append(info["name"])
	if name.begins_with("metadata/"):
		return {"name": name, "type": TYPE_NIL, "hint": 0, "hint_string": "", "usage": PROPERTY_USAGE_DEFAULT}
	_fail("%s has no property '%s'." % [_class_of(owner), name], {"alike": _alike(name, names)})
	return {}


func _alike(name: String, names: Array) -> Array:
	var scored := names.filter(func(n: String) -> bool:
		return n.contains(name) or name.contains(n) and n.length() > 3 or n.similarity(name) > ALIKE)
	scored.sort_custom(func(a: String, b: String) -> bool: return a.similarity(name) > b.similarity(name))
	return scored.slice(0, 8)


# --- values ---

func _make(type: String) -> Object:
	if ClassDB.class_exists(type):
		if ClassDB.can_instantiate(type):
			return ClassDB.instantiate(type)
		_fail("Godot can't make a %s by itself." % type)
		return null
	for known in ProjectSettings.get_global_class_list():
		if known["class"] == type:
			var script: Variant = _load(known["path"])
			if script is Script and script.can_instantiate():
				return script.new()
			_fail("%s can't be used: check %s." % [type, known["path"]])
			return null
	var names := Array(ClassDB.get_class_list())
	names.append_array(ProjectSettings.get_global_class_list().map(func(k: Dictionary) -> String: return k["class"]))
	_fail("There is no class '%s'." % type, {"alike": _alike(type, names)})
	return null


func _load(path: String) -> Resource:
	if not ResourceLoader.exists(path):
		_fail("No file %s, or Godot can't load it." % path)
		return null
	var found := load(path)
	if found == null:
		_fail("Godot could not load %s." % path)
	return found


## Reads a value the way people write them: Vector2(1, 2), #ff0000, res://a.png, new CircleShape2D, Node.CONSTANT.
func _value(text: String, info: Dictionary, owner: Object) -> Variant:
	text = text.strip_edges()
	var type: int = info.get("type", TYPE_NIL)
	if info.get("hint", 0) == PROPERTY_HINT_NODE_TYPE and text != "null":
		return _node(text.trim_prefix('"').trim_suffix('"'))
	if type in [TYPE_STRING, TYPE_STRING_NAME, TYPE_NODE_PATH] and not text.begins_with('"') and not text.begins_with("'"):
		return text
	if text.begins_with("res://"):
		return _load(text)
	if text.begins_with("new "):
		return _make(text.trim_prefix("new ").strip_edges())
	if text.begins_with("#") and Color.html_is_valid(text):
		return Color.html(text)
	if info.get("hint", 0) == PROPERTY_HINT_ENUM and type == TYPE_INT:
		var number: Variant = _choice(text, info["hint_string"])
		if number != null:
			return number
	if text.begins_with("Packed"):  # Expression reads these differently from how Godot writes them
		return str_to_var(text)
	var constant := RegEx.create_from_string("\\b([A-Z]\\w*)\\.([A-Z][A-Z0-9_]+)\\b")
	var quoted := RegEx.create_from_string("\"(\\\\.|[^\"\\\\])*\"|'(\\\\.|[^'\\\\])*'").search_all(text)
	var hits := constant.search_all(text)
	hits.reverse()  # from the end, so that earlier places stay where they are
	for found in hits:
		if quoted.any(func(q: RegExMatch) -> bool: return q.get_start() < found.get_start() and found.get_start() < q.get_end()):
			continue
		if ClassDB.class_exists(found.get_string(1)) and found.get_string(2) in ClassDB.class_get_integer_constant_list(found.get_string(1)):
			text = text.left(found.get_start()) + str(ClassDB.class_get_integer_constant(found.get_string(1), found.get_string(2))) + text.substr(found.get_end())
	var reader := Expression.new()
	if reader.parse(text) != OK:
		_fail("Can't read the value '%s'. Put text in quotes." % text)
		return null
	var value: Variant = reader.execute([], self, false)
	if reader.has_execute_failed():
		_fail("Can't read the value '%s': %s. Put text in quotes." % [text, reader.get_error_text()])
	return value


## For values inside calls: call Sprites.sprite_frames.add_frame("run", res("res://run1.png"))
func res(path: String) -> Resource:
	return _load(path)


func make(type: String) -> Object:
	return _make(type)


func node(path: String) -> Node:
	return _node(path)


## "Center" for a property whose choices are "Left,Center,Right" or "Left:0,Center:5".
func _choice(text: String, choices: String) -> Variant:
	var number := 0
	for choice in choices.split(","):
		var parts := choice.split(":")
		if parts.size() > 1:
			number = parts[1].to_int()
		if parts[0].to_lower() == text.to_lower():
			return number
		number += 1
	return null


func _fits(value: Variant, info: Dictionary) -> bool:
	var type: int = info["type"]
	var given := typeof(value)
	if type == TYPE_NIL or type == given and type != TYPE_OBJECT:
		return true
	if type == TYPE_OBJECT:
		if value == null:
			return true
		if not value is Object:
			return false
		var wanted: PackedStringArray = str(info["hint_string"]).split(",") if info["hint_string"] else PackedStringArray([str(info.get("class_name", ""))])
		for one in wanted:
			if one == "" or value.is_class(one):
				return true
			var script: Script = value.get_script()
			while script != null:
				if script.get_global_name() == one:
					return true
				script = script.get_base_script()
		return false
	var pairs := [[TYPE_INT, TYPE_FLOAT], [TYPE_BOOL, TYPE_INT], [TYPE_STRING, TYPE_STRING_NAME], [TYPE_STRING, TYPE_NODE_PATH]]
	if [type, given] in pairs or [given, type] in pairs:
		return not (type == TYPE_INT and given == TYPE_FLOAT and value != floorf(value))
	return given == TYPE_ARRAY and type >= TYPE_ARRAY


func _class_of(thing: Object) -> String:
	var script: Script = thing.get_script()
	return script.get_global_name() if script != null and script.get_global_name() else thing.get_class()


func _type_name(info: Dictionary) -> String:
	if info["type"] == TYPE_OBJECT:
		return str(info["hint_string"]) if info.get("hint_string") else str(info.get("class_name", "an object"))
	return "anything" if info["type"] == TYPE_NIL else type_string(info["type"])


func _describe(value: Variant) -> String:
	return _class_of(value) if value is Object else "%s (%s)" % [value, type_string(typeof(value))]


# --- keeping paths right when nodes move ---

## Every stored path that points at a node: in properties, and in the tracks of animations.
func _paths_to_nodes() -> Array:
	var found := []
	for from: Node in _owned(_root):
		for info in from.get_property_list():
			if info["type"] == TYPE_NODE_PATH and info["usage"] & PROPERTY_USAGE_STORAGE:
				var path: NodePath = from.get(info["name"])
				var to: Node = from.get_node_or_null(NodePath(path.get_concatenated_names())) if path.get_name_count() else null
				if to != null and not path.is_absolute():
					found.append({"from": from, "property": info["name"], "to": to, "rest": path.get_concatenated_subnames()})
			elif info["type"] in [TYPE_ARRAY, TYPE_DICTIONARY] and info["usage"] & PROPERTY_USAGE_STORAGE:
				var held: Variant = from.get(info["name"])
				for key: Variant in held if held is Dictionary else range(held.size()):
					if held[key] is NodePath and held[key].get_name_count() and not held[key].is_absolute():
						var to := from.get_node_or_null(NodePath(held[key].get_concatenated_names()))
						if to != null:
							found.append({"from": from, "property": info["name"], "key": key, "to": to, "rest": held[key].get_concatenated_subnames()})
		if from is AnimationPlayer:
			var base := from.get_node_or_null(from.root_node)
			for name: StringName in from.get_animation_list() if base != null else []:
				var animation: Animation = from.get_animation(name)
				for track in animation.get_track_count():
					var path := animation.track_get_path(track)
					var to := base.get_node_or_null(NodePath(path.get_concatenated_names()))
					if to != null:
						found.append({"from": from, "animation": animation, "track": track, "to": to, "rest": path.get_concatenated_subnames()})
	return found


func _repair(paths: Array) -> void:
	for one: Dictionary in paths:
		var rest: String = ":" + str(one["rest"]) if str(one["rest"]) else ""
		if one.has("key"):
			var held: Variant = one["from"].get(one["property"]).duplicate()
			held[one["key"]] = NodePath(str(one["from"].get_path_to(one["to"])) + rest)
			one["from"].set(one["property"], held)
		elif one.has("property"):
			one["from"].set(one["property"], NodePath(str(one["from"].get_path_to(one["to"])) + rest))
	for one: Dictionary in paths:  # after the players' own root_node paths are right again
		if one.has("track"):
			var base: Node = one["from"].get_node(one["from"].root_node)
			var path := NodePath(str(base.get_path_to(one["to"])) + (":" + str(one["rest"]) if str(one["rest"]) else ""))
			if one["animation"].track_get_path(one["track"]) == path:
				continue
			var file: String = one["animation"].resource_path
			if file and not file.contains("::"):
				_fail("%s has a track for this node, and keeps its own file. Change its path there: call .track_set_path(%d, \"%s\")" % [file, one["track"], path])
				return
			one["animation"].track_set_path(one["track"], path)


# --- show ---

func _show() -> Dictionary:
	if _thing != null:
		return {"file": _path, "type": _class_of(_thing), "set": _stored(_thing)}
	var state: SceneState = load(_path).get_state()
	var nodes := []
	for i in state.get_node_count():
		var path := str(state.get_node_path(i)).trim_prefix("./")
		var entry := {"node": path}
		if i == 0:
			entry["name"] = str(state.get_node_name(0))
		if state.get_node_type(i):
			entry["type"] = str(state.get_node_type(i))
		if state.get_node_instance(i) != null:
			entry["scene"] = state.get_node_instance(i).resource_path
		if state.get_node_groups(i):
			entry["groups"] = Array(state.get_node_groups(i))
		var properties := {}
		for p in state.get_node_property_count(i):
			properties[str(state.get_node_property_name(i, p))] = _plain(state.get_node_property_value(i, p))
		if properties:
			entry["set"] = properties
		nodes.append(entry)
	var answer := {"file": _path, "nodes": nodes}
	var links := []
	for c in state.get_connection_count():
		links.append("%s.%s -> %s.%s" % [str(state.get_connection_source(c)).trim_prefix("./"), state.get_connection_signal(c),
			str(state.get_connection_target(c)).trim_prefix("./"), state.get_connection_method(c)])
	if links:
		answer["connected"] = links
	return answer


func _stored(thing: Object) -> Dictionary:
	var found := {}
	for info in thing.get_property_list():
		if not info["usage"] & PROPERTY_USAGE_STORAGE or info["name"] in ["resource_local_to_scene", "resource_path", "resource_name", "script", "resource_scene_unique_id"]:
			continue
		var value: Variant = thing.get(info["name"])
		if value == null or value == ClassDB.class_get_property_default_value(thing.get_class(), info["name"]):
			continue
		found[info["name"]] = _plain(value)
	return found


## Short and readable. Long data is cut, with its size.
func _plain(value: Variant) -> Variant:
	if value is Resource:
		if value.resource_path and not value.resource_path.contains("::"):
			return value.resource_path
		return {"new": _class_of(value), "set": _stored(value)}
	if value is Object:
		return str(value)
	if value is bool or value is int or value is float or value is String or value == null:
		return value.left(300) if value is String else value
	if value is Array and value.size() <= 40:
		return value.map(_plain)
	if value is Dictionary and value.size() <= 40:
		var out := {}
		for key: Variant in value:
			out[str(key)] = _plain(value[key])
		return out
	var text := var_to_str(value)
	return text if text.length() <= 300 else "%s... (%d characters)" % [text.left(120), text.length()]


# --- project ---

func _project(request: Dictionary) -> Dictionary:
	var steps: Array = request["steps"]
	if steps.is_empty():
		return {"changed_from_default": _changed_settings()}
	for name: String in _changed_settings():
		_settings_kept[name] = true
	for step: Dictionary in steps:
		call("_project_" + step["do"], step)
		if _problem:
			_more["step"] = step["text"]
			_more["saved"] = false
			return {}
	if _buses_changed:
		_save_buses()
		if _problem:
			return {}
	# Godot leaves a setting out of the file when it equals the default of the Godot that saves it, and defaults
	# differ between Godots: the trimmed one's renderer is gl_compatibility, the standard one's forward_plus. So
	# every setting the file had, and every one a step set, is written whatever this Godot's default is: only
	# `reset` takes one out. This Godot ends after saving, so nothing else sees the defaults changed.
	for name: String in _settings_kept:
		if ProjectSettings.has_setting(name):
			ProjectSettings.set_initial_value(name, null)
	var error := ProjectSettings.save()
	if error != OK:
		_fail("Could not save project.godot: %s" % error_string(error))
	return {"saved": "res://project.godot", "results": _results} if _results else {"saved": "res://project.godot"}


func _changed_settings() -> Dictionary:
	var found := {}
	var file := ConfigFile.new()
	file.load("res://project.godot")
	for section in file.get_sections():
		for key in file.get_section_keys(section):
			var name := section + "/" + key
			var value: Variant = file.get_value(section, key)
			found[name] = value["events"].map(func(e: InputEvent) -> String: return e.as_text()) if section == "input" else _plain(value)
	return found


func _project_get(step: Dictionary) -> void:
	if not ProjectSettings.has_setting(step["name"]):
		_unknown_setting(step["name"])
		return
	_results.append({step["name"]: _plain(ProjectSettings.get_setting(step["name"]))})


func _project_set(step: Dictionary) -> void:
	var name: String = step["name"]
	for info in ProjectSettings.get_property_list():
		if info["name"] == name:
			var value: Variant = step["value"].strip_edges() if info["type"] == TYPE_STRING and step["value"].begins_with("res://") \
				else _value(step["value"], info, null)
			if _problem:
				return
			if not _fits(value, info):
				_fail("%s wants %s, not %s." % [name, _type_name(info), _describe(value)])
				return
			if info["type"] == TYPE_INT:
				value = int(value)
			elif info["type"] == TYPE_FLOAT:
				value = float(value)
			ProjectSettings.set_setting(name, value)
			_settings_kept[name] = true
			return
	if name.get_slice("/", 0) in ["layer_names", "game", "global_group"]:  # free to add to
		ProjectSettings.set_setting(name, _value(step["value"], {}, null))
		return
	_unknown_setting(name)


func _project_reset(step: Dictionary) -> void:
	if not ProjectSettings.has_setting(step["name"]):
		_unknown_setting(step["name"])
		return
	ProjectSettings.set_setting(step["name"], ProjectSettings.property_get_revert(step["name"]))
	_settings_kept.erase(step["name"])


func _unknown_setting(name: String) -> void:
	var names := ProjectSettings.get_property_list().map(func(i: Dictionary) -> String: return i["name"])
	var alike := names.filter(func(n: String) -> bool: return n.contains(name.get_file()))
	_fail("There is no setting '%s'. Settings of your own can go under game/." % name,
		{"alike": alike.slice(0, 12) if alike else _alike(name, names)})


func _project_action(step: Dictionary) -> void:
	var events := []
	for text: String in step["inputs"]:
		var event := _input_event(text)
		if event == null:
			return
		events.append(event)
	ProjectSettings.set_setting("input/" + step["name"], {"deadzone": step["deadzone"], "events": events})


func _project_unaction(step: Dictionary) -> void:
	if not ProjectSettings.has_setting("input/" + step["name"]):
		_fail("There is no input action '%s'." % step["name"])
		return
	ProjectSettings.set_setting("input/" + step["name"], null)


## "key:Space", "key:Ctrl+S", "mouse:left", "pad:a", "stick:left_x-"
func _input_event(text: String) -> InputEvent:
	var kind := text.get_slice(":", 0)
	var what := text.get_slice(":", 1)
	var mouse := {"left": 1, "right": 2, "middle": 3, "wheel_up": 4, "wheel_down": 5}
	var pad := {"a": 0, "b": 1, "x": 2, "y": 3, "back": 4, "guide": 5, "start": 6, "left_stick": 7, "right_stick": 8,
		"left_shoulder": 9, "right_shoulder": 10, "up": 11, "down": 12, "left": 13, "right": 14}
	var stick := {"left_x": 0, "left_y": 1, "right_x": 2, "right_y": 3, "left_trigger": 4, "right_trigger": 5}
	var event: InputEvent
	if kind == "key":
		# The modifiers are read here: Godot names Meta differently on each system ("Command", "Windows").
		var parts := what.split("+")
		var code := OS.find_keycode_from_string(parts[-1]) if parts[-1] != "" else KEY_NONE
		if code == KEY_NONE:
			_fail("There is no key '%s'. Examples: Space, A, Up, Escape, Ctrl+S." % what)
			return null
		var held := {}
		for part in parts.slice(0, -1):
			var named := {"ctrl": "ctrl", "control": "ctrl", "shift": "shift", "alt": "alt", "option": "alt",
				"meta": "meta", "cmd": "meta", "command": "meta", "super": "meta", "windows": "meta", "win": "meta"}
			if not named.has(part.to_lower()):
				_fail("There is no modifier '%s' in '%s'. Use Ctrl, Shift, Alt or Meta." % [part, what])
				return null
			held[named[part.to_lower()]] = true
		event = InputEventKey.new()
		event.physical_keycode = code & KEY_CODE_MASK
		event.ctrl_pressed = held.has("ctrl")
		event.shift_pressed = held.has("shift")
		event.alt_pressed = held.has("alt")
		event.meta_pressed = held.has("meta")
	elif kind == "mouse" and mouse.has(what):
		event = InputEventMouseButton.new()
		event.button_index = mouse[what]
	elif kind == "pad" and pad.has(what):
		event = InputEventJoypadButton.new()
		event.button_index = pad[what]
	elif kind == "stick" and stick.has(what.trim_suffix("-").trim_suffix("+")):
		event = InputEventJoypadMotion.new()
		event.axis = stick[what.trim_suffix("-").trim_suffix("+")]
		event.axis_value = -1.0 if what.ends_with("-") else 1.0
	else:
		_fail("Can't read the input '%s'." % text, {"kinds": ["key:Space", "mouse:" + "|".join(mouse.keys()),
			"pad:" + "|".join(pad.keys()), "stick:" + "|".join(stick.keys()) + " then + or -"]})
		return null
	event.device = -1
	return event


func _project_autoload(step: Dictionary) -> void:
	if step["path"] == "":
		if not ProjectSettings.has_setting("autoload/" + step["name"]):
			_fail("There is no autoload '%s'." % step["name"])
			return
		ProjectSettings.set_setting("autoload/" + step["name"], null)
	elif not step["name"].is_valid_ascii_identifier():
		_fail("'%s' can't be a name in scripts." % step["name"])
	elif step["path"].get_extension() not in ["gd", "tscn", "scn", "cs"]:
		_fail("An autoload is a script or a scene.")
	elif not ResourceLoader.exists(step["path"]):
		_fail("No file %s." % step["path"])
	else:
		ProjectSettings.set_setting("autoload/" + step["name"], "*" + step["path"])
