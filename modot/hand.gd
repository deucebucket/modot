extends SceneTree
## Makes and changes scenes, resources and project settings with Godot's own code, so names and types are
## checked and files are saved the way the editor saves them. Reads a request file, writes an answer file.
## Nothing is saved unless every step worked.

const ALIKE := 0.5

var _path := ""
var _root: Node  # when a scene is open
var _thing: Resource  # when a resource is open
var _problem := ""
var _more := {}
var _results := []


func _initialize() -> void:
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
	quit()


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
		call("_step_" + steps[i]["do"], steps[i])
		if _problem:
			_more["step"] = steps[i]["text"]
			_more["saved"] = false
	if _problem:
		return {}
	if steps.is_empty():
		return _show()
	_save()
	var answer := {"saved": _path}
	if _results:
		answer["results"] = _results
	return answer


func _open() -> void:
	var loaded := ResourceLoader.load(_path, "", ResourceLoader.CACHE_MODE_IGNORE)
	if loaded == null:
		_fail("Godot could not load %s." % _path)
	elif loaded is PackedScene:
		_root = loaded.instantiate(PackedScene.GEN_EDIT_STATE_MAIN)
		if _root == null:
			_fail("Godot could not open the scene %s." % _path)
	else:
		_thing = loaded


func _save() -> void:
	var saved: Resource = _thing
	if _root != null:
		saved = PackedScene.new()
		var packed: Error = saved.pack(_root)
		if packed != OK:
			_fail("Could not pack the scene: %s" % error_string(packed))
			return
	DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(_path.get_base_dir()))
	var error := ResourceSaver.save(saved, _path)
	if error != OK:
		_fail("Could not save %s: %s" % [_path, error_string(error)])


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
	var parent := _node(step["in"])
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
	if parent.has_node(NodePath(made.name)):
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
	for path: NodePath in owned:
		if twin.has_node(path):
			twin.get_node(path).owner = _root


func _step_group(step: Dictionary) -> void:
	var node := _node(step["node"])
	if node != null:
		node.add_to_group(step["group"], true)


func _step_ungroup(step: Dictionary) -> void:
	var node := _node(step["node"])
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
	var from := _node(step["node"])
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
	var value: Variant = _value(step["value"], info if spot["rest"].is_empty() else {}, owner)
	if _problem:
		return
	if spot["rest"].is_empty():
		if not _fits(value, info):
			_fail("%s wants %s, not %s." % [step["target"], _type_name(info), _describe(value)])
			return
		owner.set(info["name"], value)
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


## A node that this scene may change the structure of: not one that belongs to an instance inside it.
func _own_node(path: String) -> Node:
	var node := _node(path)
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
	for found in constant.search_all(text):
		if ClassDB.class_exists(found.get_string(1)) and found.get_string(2) in ClassDB.class_get_integer_constant_list(found.get_string(1)):
			text = text.replace(found.get_string(), str(ClassDB.class_get_integer_constant(found.get_string(1), found.get_string(2))))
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
			if one == "" or value.is_class(one) or not ClassDB.class_exists(one):
				return true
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
		if one.has("property"):
			one["from"].set(one["property"], NodePath(str(one["from"].get_path_to(one["to"])) + rest))
	for one: Dictionary in paths:  # after the players' own root_node paths are right again
		if one.has("track"):
			var base: Node = one["from"].get_node(one["from"].root_node)
			one["animation"].track_set_path(one["track"], NodePath(str(base.get_path_to(one["to"])) + (":" + str(one["rest"]) if str(one["rest"]) else "")))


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
	for step: Dictionary in steps:
		call("_project_" + step["do"], step)
		if _problem:
			_more["step"] = step["text"]
			_more["saved"] = false
			return {}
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
		var code := OS.find_keycode_from_string(what)
		if code == KEY_NONE:
			_fail("There is no key '%s'. Examples: Space, A, Up, Escape, Ctrl+S." % what)
			return null
		event = InputEventKey.new()
		event.physical_keycode = code & KEY_CODE_MASK
		event.ctrl_pressed = code & KEY_MASK_CTRL != 0
		event.shift_pressed = code & KEY_MASK_SHIFT != 0
		event.alt_pressed = code & KEY_MASK_ALT != 0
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
	elif not ResourceLoader.exists(step["path"]):
		_fail("No file %s." % step["path"])
	else:
		ProjectSettings.set_setting("autoload/" + step["name"], "*" + step["path"])
