extends "res://full_pcg/godot/auto_combat_level.gd"

const Navigation = preload("res://full_pcg/godot/navigation_v3/combat_navigation_level.gd")

# The certified selector uses these actual bodies and the live physics world.
# Its helper receives references only and is never added to the scene tree.
var waypoint_picker := Navigation.new()
var observing := false
var chase_observation := {}


func load_package(path: String) -> bool:
	if not super.load_package(path):
		return false
	NavigationServer3D.map_set_merge_rasterizer_cell_scale(maps["boss"], Navigation.BOSS_MERGE_FACTOR)
	return true


func _exit_tree() -> void:
	waypoint_picker.free()
	super._exit_tree()


func _boss_move(delta: float) -> void:
	var before := _flat(boss_body.position)
	chase_observation = {"step": tick, "smashing": smash_id, "route": {}, "collisions": []}
	observing = true
	super._boss_move(delta)
	observing = false
	chase_observation["motion_m"] = before.distance_to(_flat(boss_body.position))
	chase_observation["boss_after"] = xz(boss_body.position)
	for i in range(boss_body.get_slide_collision_count()):
		var collision := boss_body.get_slide_collision(i)
		for j in range(collision.get_collision_count()):
			var collider := collision.get_collider(j)
			if collider is CollisionObject3D:
				chase_observation.collisions.append({"body": str(collider.name), "layer": collider.collision_layer})


func nav_path(role: String, start: Vector3, finish: Vector3) -> PackedVector3Array:
	var path := super.nav_path(role, start, finish)
	if observing and role == "boss" and chase_observation.route.is_empty():
		var route_length := 0.0
		if not path.is_empty():
			route_length = start.distance_to(path[0])
			for i in range(1, path.size()):
				route_length += path[i-1].distance_to(path[i])
		chase_observation.route = {"target": xz(finish), "points": path.size(), "length_m": route_length,
			"end_gap_m": null if path.is_empty() else path[-1].distance_to(finish)}
	return path


func _boss_waypoint(start: Vector3, path: PackedVector3Array) -> Vector3:
	waypoint_picker.boss_body = boss_body
	waypoint_picker.player_body = player_body
	waypoint_picker.layout_scale = layout_scale
	waypoint_picker.combat = combat
	var selected := waypoint_picker.select_waypoint(start, path)
	chase_observation["selected"] = xz(selected)
	chase_observation["selection"] = waypoint_picker.waypoint_decision.duplicate()
	return selected


func xz(point3: Vector3) -> Array:
	return [point3.x, point3.z]
