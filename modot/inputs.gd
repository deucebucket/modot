extends RefCounted
## Turns "key:Ctrl+S", "mouse:left", "pad:a" and "stick:left_x-" into Godot's input events.

const MOUSE := {"left": 1, "right": 2, "middle": 3, "wheel_up": 4, "wheel_down": 5, "wheel_left": 6, "wheel_right": 7}
const PAD := {"a": 0, "b": 1, "x": 2, "y": 3, "back": 4, "guide": 5, "start": 6, "left_stick": 7, "right_stick": 8,
	"left_shoulder": 9, "right_shoulder": 10, "up": 11, "down": 12, "left": 13, "right": 14}
const STICK := {"left_x": 0, "left_y": 1, "right_x": 2, "right_y": 3, "left_trigger": 4, "right_trigger": 5}

var problem := ""


static func kinds() -> Array:
	return ["key:Space", "mouse:" + "|".join(MOUSE.keys()), "pad:" + "|".join(PAD.keys()), "stick:" + "|".join(STICK.keys()) + " then + or -"]


func read(text: String) -> InputEvent:
	var kind := text.get_slice(":", 0)
	var what := text.substr(kind.length() + 1)
	var axis := what.trim_suffix("-").trim_suffix("+")
	if kind == "key":
		var code := OS.find_keycode_from_string(what)
		if code & KEY_CODE_MASK == KEY_NONE:
			problem = "There is no key '%s'. Examples: Space, A, Up, Escape, Ctrl+S." % what
			return null
		var key := InputEventKey.new()
		key.physical_keycode = code & KEY_CODE_MASK
		key.ctrl_pressed = code & KEY_MASK_CTRL != 0
		key.shift_pressed = code & KEY_MASK_SHIFT != 0
		key.alt_pressed = code & KEY_MASK_ALT != 0
		key.meta_pressed = code & KEY_MASK_META != 0
		return key
	if kind == "mouse" and MOUSE.has(what):
		var button := InputEventMouseButton.new()
		button.button_index = MOUSE[what]
		return button
	if kind == "pad" and PAD.has(what):
		var button := InputEventJoypadButton.new()
		button.button_index = PAD[what]
		return button
	if kind == "stick" and STICK.has(axis):
		var motion := InputEventJoypadMotion.new()
		motion.axis = STICK[axis]
		motion.axis_value = -1.0 if what.ends_with("-") else 1.0
		return motion
	problem = "Can't read the input '%s'." % text
	return null
