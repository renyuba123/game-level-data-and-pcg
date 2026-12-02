extends "res://full_pcg/godot/navigation_v2/combat_navigation_level.gd"

var selected_waypoint := Vector3.ZERO


func _boss_waypoint(start: Vector3, path: PackedVector3Array) -> Vector3:
	selected_waypoint = super._boss_waypoint(start, path)
	return selected_waypoint
