extends Node3D
## Light, fog, a shiny and a dull surface and a black box: what renderers draw differently.


func _ready() -> void:
	var world := WorldEnvironment.new()
	world.environment = Environment.new()
	world.environment.background_mode = Environment.BG_COLOR
	world.environment.background_color = Color(0.3, 0.4, 0.6)
	world.environment.fog_enabled = true
	world.environment.fog_density = 0.02
	add_child(world)
	var sun := DirectionalLight3D.new()
	sun.name = "Sun"
	sun.rotation_degrees = Vector3(-50, 30, 0)
	add_child(sun)
	var camera := Camera3D.new()
	camera.position = Vector3(0, 1, 6)
	add_child(camera)
	_thing("Shiny", SphereMesh.new(), Vector3(-2, 0, 0), Color(0.8, 0.1, 0.1), 1.0, 0.1)  # shiny
	_thing("Dull", BoxMesh.new(), Vector3(0, 0, 0), Color(0.2, 0.7, 0.2), 0.0, 1.0)  # dull
	_thing("Black", BoxMesh.new(), Vector3(2, 0, 0), Color.BLACK, 0.0, 0.5)


func _thing(name: String, mesh: Mesh, at: Vector3, color: Color, metal: float, rough: float) -> void:
	var material := StandardMaterial3D.new()
	material.albedo_color = color
	material.metallic = metal
	material.roughness = rough
	var thing := MeshInstance3D.new()
	thing.name = name
	thing.mesh = mesh
	thing.material_override = material
	thing.position = at
	add_child(thing)
