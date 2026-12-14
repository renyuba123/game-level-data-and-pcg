extends "res://full_pcg/godot/navigation_v2/acceptance_level.gd"

var merge_factor := 0.01
var diagnosis := {}
var capture_queries := false


func load_package(path: String) -> bool:
	if not super.load_package(path):
		return false
	NavigationServer3D.map_set_merge_rasterizer_cell_scale(maps["boss"], merge_factor)
	return true


func _boss_move(delta: float) -> void:
	diagnosis = {"queries": []}
	capture_queries = true
	super._boss_move(delta)
	capture_queries = false


func nav_path(role: String, start: Vector3, finish: Vector3) -> PackedVector3Array:
	var path := super.nav_path(role, start, finish)
	if capture_queries:
		diagnosis.queries.append({"role": role, "from": coords(start), "to": coords(finish), "path": path_points(path)})
	return path


func _nearest_closed_gate(start: Vector3) -> Vector3:
	var target := super._nearest_closed_gate(start)
	if capture_queries:
		diagnosis["fallback_gate"] = coords(target)
	return target


func _boss_waypoint(start: Vector3, path: PackedVector3Array) -> Vector3:
	var selected := super._boss_waypoint(start, path)
	var candidates: Array = []
	var chosen_by_sweep := -1
	for i in range(path.size() - 1, -1, -1):
		var move := path[i] - start
		var candidate := {"index": i, "point": coords(path[i]), "distance_m": move.length()}
		if chosen_by_sweep >= 0:
			candidate["reason"] = "not_tested_after_selection"
		elif move.length() <= .01:
			candidate["reason"] = "within_origin_tolerance"
		elif move.length() > 2.0 * layout_scale:
			candidate["reason"] = "outside_lookahead"
		else:
			var contact := KinematicCollision3D.new()
			if boss_body.test_move(boss_body.transform, move, contact):
				candidate["reason"] = "sweep_blocked"
				candidate["travel"] = coords(contact.get_travel())
				var objects: Array = []
				for j in range(contact.get_collision_count()):
					var collider := contact.get_collider(j)
					objects.append({"body": str(collider.name) if collider is Node else null,
						"layer": collider.collision_layer if collider is CollisionObject3D else null})
				candidate["colliders"] = objects
			else:
				candidate["reason"] = "clear_sweep"
				chosen_by_sweep = i
		candidates.append(candidate)
	var chosen := chosen_by_sweep
	if chosen < 0:
		for i in range(path.size()):
			if path[i].distance_to(start) > .05:
				chosen = i
				break
	var predicted := start if chosen < 0 else path[chosen]
	diagnosis.merge({"path": path_points(path), "candidates": candidates, "selected_index": chosen,
		"selected_by": "sweep" if chosen_by_sweep >= 0 else ("fallback" if chosen >= 0 else "hold"),
		"selected": coords(selected), "observer_matches_native": predicted.is_equal_approx(selected)})
	return selected


func coords(v: Vector3) -> Array:
	return [v.x, v.y, v.z]


func path_points(path: PackedVector3Array) -> Array:
	var points: Array = []
	for node in path:
		points.append(coords(node))
	return points
