extends Node2D
## Walk right to the goal. Small enough to know the right answer to every test.

var speed := 0.0
var steps := 0
var pressed := 0
var lean := 0.0
var turned := Vector2.ZERO
var wheel := 0
var keys_let_go := 0
var dropped := 0


func _ready() -> void:
	add_to_group("modot")
	var button := Button.new()
	button.name = "Menu"
	button.position = Vector2(400, 400)
	button.pressed.connect(func() -> void: pressed += 1)
	add_child(button)
	button.grab_focus()
	var field := LineEdit.new()
	field.name = "Name"
	field.position = Vector2(400, 300)
	field.size = Vector2(200, 30)
	add_child(field)
	# Drag the crate onto the shelf.
	var crate := ColorRect.new()
	crate.name = "Crate"
	crate.position = Vector2(600, 100)
	crate.size = Vector2(40, 40)
	crate.set_drag_forwarding(func(_at: Vector2) -> Variant: return "crate", Callable(), Callable())
	add_child(crate)
	var shelf := ColorRect.new()
	shelf.name = "Shelf"
	shelf.position = Vector2(700, 100)
	shelf.size = Vector2(60, 60)
	shelf.set_drag_forwarding(Callable(), func(_at: Vector2, data: Variant) -> bool: return data == "crate",
		func(_at: Vector2, _data: Variant) -> void: dropped += 1)
	add_child(shelf)
	var items: Array = JSON.parse_string(FileAccess.get_file_as_string("res://data/things.json"))
	speed = items[0]["speed"]


func _physics_process(_delta: float) -> void:
	steps += 1
	lean = Input.get_action_raw_strength("ui_right")
	if Input.is_action_pressed("ui_right"):
		position.x += speed


func _input(event: InputEvent) -> void:
	if event is InputEventMouseMotion:
		turned += event.relative
	elif event is InputEventMouseButton and event.pressed and event.button_index == MOUSE_BUTTON_WHEEL_DOWN:
		wheel += 1
	elif event is InputEventKey and not event.pressed:
		keys_let_go += 1


func modot_state() -> Dictionary:
	return {"x": position.x, "steps": steps}


func modot_over() -> bool:
	return position.x >= 1000.0


func modot_break() -> void:
	var nothing: Node = null
	nothing.queue_free()


## A worn-out stick, resting slightly to the right when modot takes over.
func modot_drift() -> void:
	var event := InputEventJoypadMotion.new()
	event.axis = JOY_AXIS_LEFT_X
	event.axis_value = 0.2
	Input.parse_input_event(event)
	Input.flush_buffered_events()


func modot_leave() -> void:
	position.x = -500.0
