extends "res://full_pcg/godot/navigation_v3/combat_navigation_level.gd"

const Goal = preload("res://full_pcg/godot/navigation_v4/target_projection.gd")

var target_projection := Goal.new()
var first_chase := false


func _boss_move(delta: float) -> void:
	first_chase = true
	super._boss_move(delta)
	first_chase = false


func nav_path(role: String, start: Vector3, finish: Vector3) -> PackedVector3Array:
	var raw := super.nav_path(role, start, finish)
	if first_chase and role == "boss":
		first_chase = false
		return target_projection.route(self, start, finish, raw)
	return raw


func point_coords(at: Vector3) -> Array:
	return [at.x, at.z]
