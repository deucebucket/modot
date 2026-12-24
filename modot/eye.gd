extends RefCounted
## Takes pictures of the running game and works out where things are in them.
## All coordinates are image pixels, measured from the top left.

const SHEET_COLUMNS := 3
const SHEET_FRAMES := 9
const SHEET_CELL := 480
const MAX_SEEN := 60

var tree: SceneTree
var _film_dir := ""
var _film_count := 0
var light_way := false


func _to_picture() -> Transform2D:
	return tree.call("_to_picture")


func shoot() -> Image:
	RenderingServer.force_draw(false)
	return tree.root.get_texture().get_image()


## Everything with a known place: the game's own marks first, then sprites, UI and hitboxes.
func survey(contract: Node) -> Array[Dictionary]:
	var found: Array[Dictionary] = []
	if contract != null and contract.has_method("modot_marks"):
		var to_image := _to_image(contract)
		for mark: Dictionary in contract.modot_marks():
			var size: Vector2 = mark.get("size", Vector2.ZERO)
			var rect := Rect2(mark["position"] - size / 2.0, size)
			found.append({"name": str(mark["name"]), "type": "mark", "rect": to_image * rect})
	_survey_node(tree.current_scene, found)
	return found


func _to_image(item: Node) -> Transform2D:
	var stretch := _to_picture()
	if item is CanvasItem:
		# Marks are in world coordinates, so leave out the item's own transform.
		return stretch * item.get_canvas_transform()
	return stretch * tree.root.canvas_transform


func _survey_node(node: Node, found: Array[Dictionary]) -> void:
	if node is CanvasItem and not node.visible or node is SubViewport:
		return
	var stretch := _to_picture()
	if node is CanvasItem:
		var local := _local_rect(node)
		if local.size != Vector2.ZERO:
			var entry := {"name": str(tree.current_scene.get_path_to(node)), "type": node.get_class(),
				"rect": stretch * node.get_global_transform_with_canvas() * local}
			if "text" in node and str(node.text) != "":
				entry["text"] = str(node.text).left(80)
			found.append(entry)
	# Named in quotes, because the trimmed Godot has no 3D and would refuse a script that uses its types.
	elif node.is_class("VisualInstance3D") and node.is_visible_in_tree():
		var camera: Node = tree.root.call("get_camera_3d")
		if camera != null and not camera.is_position_behind(node.global_position):
			var at: Vector2 = stretch * camera.unproject_position(node.global_position)
			found.append({"name": str(tree.current_scene.get_path_to(node)), "type": node.get_class(),
				"rect": Rect2(at, Vector2.ZERO)})
	for child in node.get_children():
		_survey_node(child, found)


func _local_rect(item: CanvasItem) -> Rect2:
	if item is Container or item.get_class() == "Control":
		return Rect2()  # layout only: nothing to see
	if item is Control:
		return Rect2(Vector2.ZERO, item.size)
	if item is Sprite2D:
		return item.get_rect()
	if item is AnimatedSprite2D and item.sprite_frames != null:
		var texture: Texture2D = item.sprite_frames.get_frame_texture(item.animation, item.frame)
		if texture != null:
			var size := texture.get_size()
			return Rect2(item.offset - (size / 2.0 if item.centered else Vector2.ZERO), size)
	if item is CollisionShape2D and item.shape != null:
		return item.shape.get_rect()
	return Rect2()


## Boxes and names over everything found. Free the result after the picture is taken.
func overlay(found: Array[Dictionary]) -> CanvasLayer:
	var layer := CanvasLayer.new()
	layer.layer = 127
	layer.transform = _to_picture().affine_inverse()
	var canvas := Node2D.new()
	canvas.draw.connect(func() -> void:
		var font := ThemeDB.fallback_font
		for i in found.size():
			var rect: Rect2 = found[i]["rect"]
			var color := Color.from_hsv(fmod(i * 0.381966, 1.0), 0.8, 1.0)
			canvas.draw_rect(rect.grow(1.0), color, false, 2.0)
			var at := Vector2(rect.position.x, rect.position.y - 4.0)
			var label: String = found[i]["name"].get_file()
			canvas.draw_string_outline(font, at, label, HORIZONTAL_ALIGNMENT_LEFT, -1, 13, 4, Color.BLACK)
			canvas.draw_string(font, at, label, HORIZONTAL_ALIGNMENT_LEFT, -1, 13, color))
	layer.add_child(canvas)
	tree.root.add_child(layer)
	return layer


## Sorts what was found into what the picture shows and what is outside it.
func report(found: Array[Dictionary], size: Vector2i) -> Dictionary:
	var frame := Rect2(Vector2.ZERO, size)
	var seen := []
	var outside := []
	for item in found:
		var rect: Rect2 = item["rect"]
		if not frame.intersects(rect, true):
			outside.append(item["name"])
			continue
		var entry := item.duplicate()
		entry["rect"] = plain(rect)
		if not frame.encloses(rect):
			entry["cut_off"] = true
		seen.append(entry)
	var result := {"size": [size.x, size.y], "drawn_by": _drawn_by(), "seen": seen.slice(0, MAX_SEEN)}
	if seen.size() > MAX_SEEN:
		result["not_listed"] = seen.size() - MAX_SEEN
	if outside:
		result["off_screen"] = {"count": outside.size(), "names": outside.slice(0, 10)}
	return result


## Which renderer made the picture, since a different one than players use can look different.
func _drawn_by() -> String:
	var modern: bool = RenderingServer.has_method("get_rendering_device") and RenderingServer.call("get_rendering_device") != null
	var method := "Vulkan, Metal or D3D12" if modern else "OpenGL"
	if RenderingServer.has_method("get_current_rendering_method"):
		method = RenderingServer.call("get_current_rendering_method")
	return "%s on %s" % [method, RenderingServer.get_video_adapter_name()]


## What draws the pictures, so an agent knows whether looks and times are those of a graphics card.
func screen() -> Dictionary:
	var adapter := RenderingServer.get_video_adapter_name()
	var software := RenderingServer.get_video_adapter_type() == 4  # RenderingDevice.DEVICE_TYPE_CPU, a class the trimmed Godot lacks
	for name in ["llvmpipe", "lavapipe", "softpipe", "swiftshader", "microsoft basic render"]:
		software = software or adapter.to_lower().contains(name)
	var result := {"adapter": adapter, "vendor": RenderingServer.get_video_adapter_vendor(), "software": software}
	var asks := {"renderer": "get_current_rendering_method", "driver": "get_current_rendering_driver_name"}
	for key: String in asks:
		if RenderingServer.has_method(asks[key]):  # not in every Godot 4
			result[key] = RenderingServer.call(asks[key])
	return result


func plain(rect: Rect2) -> Array:
	return [roundi(rect.position.x), roundi(rect.position.y), roundi(rect.size.x), roundi(rect.size.y)]


## The part of the picture around a rect, enlarged when it is small.
func crop(image: Image, rect: Rect2) -> Dictionary:
	var around := rect.grow(maxf(60.0, maxf(rect.size.x, rect.size.y) * 0.4))
	var area := Rect2i(around).intersection(Rect2i(Vector2i.ZERO, image.get_size()))
	if not area.has_area():
		return {}
	var part := image.get_region(area)
	var zoom := clampi(640 / maxi(area.size.x, area.size.y), 1, 4)
	if zoom > 1:
		part.resize(area.size.x * zoom, area.size.y * zoom, Image.INTERPOLATE_NEAREST)
	return {"image": part, "crop": plain(Rect2(area)), "zoom": zoom}


# --- film ---

func film_start(dir: String) -> void:
	_film_dir = dir
	_film_count = 0


func film_frame() -> void:
	var image := shoot()
	if light_way:  # smaller stills: quicker to make and to read
		image.resize(maxi(image.get_width() / 2, 1), maxi(image.get_height() / 2, 1), Image.INTERPOLATE_BILINEAR)
	image.save_jpg(_frame_path(_film_count), 0.92)
	_film_count += 1


## Potato mode: no extra samples, smaller film stills. Chosen on purpose, or because there is no graphics card.
func go_light() -> Dictionary:
	light_way = true
	# By name: the trimmed Godot has no 3D, and naming a property it lacks would refuse this whole script.
	var off := {"msaa_2d": 0, "msaa_3d": 0, "screen_space_aa": 0, "use_taa": false, "use_debanding": false}
	for setting: String in off:
		if setting in tree.root:
			tree.root.set(setting, off[setting])
	return {"ok": true}


## The reference scaled to the shot's height, to its right, with a gap between them.
func side_by_side(shot: Image, reference: Image) -> Image:
	var other: Image = reference.duplicate()
	other.convert(Image.FORMAT_RGBA8)
	var height := shot.get_height()
	other.resize(maxi(roundi(other.get_width() * height / float(other.get_height())), 1), height, Image.INTERPOLATE_BILINEAR)
	var both := Image.create(shot.get_width() + 8 + other.get_width(), height, false, Image.FORMAT_RGBA8)
	both.fill(Color.WHITE)
	var mine: Image = shot.duplicate()
	mine.convert(Image.FORMAT_RGBA8)
	both.blit_rect(mine, Rect2i(Vector2i.ZERO, mine.get_size()), Vector2i.ZERO)
	both.blit_rect(other, Rect2i(Vector2i.ZERO, other.get_size()), Vector2i(shot.get_width() + 8, 0))
	return both


## Light numbers to compare pictures by: the darkest and the brightest hundredth, the middle brightness,
## and how colorful it is on average. All from 0 to 1.
func light(image: Image) -> Dictionary:
	var small: Image = image.duplicate()
	small.convert(Image.FORMAT_RGB8)
	var width := mini(small.get_width(), 256)
	small.resize(width, maxi(roundi(small.get_height() * width / float(small.get_width())), 1), Image.INTERPOLATE_NEAREST)
	var levels := PackedFloat32Array()
	var colorful := 0.0
	for y in small.get_height():
		for x in small.get_width():
			var color := small.get_pixel(x, y)
			levels.append(0.2126 * color.r + 0.7152 * color.g + 0.0722 * color.b)
			colorful += color.s
	levels.sort()
	var last := levels.size() - 1
	return {"darkest": snappedf(levels[int(last * 0.01)], 0.01), "brightest": snappedf(levels[int(last * 0.99)], 0.01),
		"middle": snappedf(levels[last / 2], 0.01), "saturation": snappedf(colorful / levels.size(), 0.01)}


func _frame_path(index: int) -> String:
	return _film_dir.path_join("frame_%05d.jpg" % index)


## One picture with stills spread evenly over the film. Returns the frame number of each.
func film_sheet(path: String) -> Array:
	var amount := mini(_film_count, SHEET_FRAMES)
	var picks := []
	var sheet: Image
	var cell := Vector2i.ZERO
	for i in amount:
		var index := roundi(i * (_film_count - 1) / float(maxi(amount - 1, 1)))
		picks.append(index)
		var still := Image.load_from_file(_frame_path(index))
		if sheet == null:
			cell = Vector2i(SHEET_CELL, SHEET_CELL * still.get_height() / still.get_width())
			var rows := ceili(amount / float(SHEET_COLUMNS))
			sheet = Image.create(mini(amount, SHEET_COLUMNS) * (cell.x + 4), rows * (cell.y + 4), false,
				still.get_format())
		still.resize(cell.x, cell.y, Image.INTERPOLATE_LANCZOS)
		sheet.blit_rect(still, Rect2i(Vector2i.ZERO, cell),
			Vector2i(i % SHEET_COLUMNS * (cell.x + 4), i / SHEET_COLUMNS * (cell.y + 4)))
	if sheet != null:
		sheet.save_png(path)
	return picks
