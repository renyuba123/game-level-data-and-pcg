extends "res://full_pcg/godot/replay_combat_level.gd"

# Observe the original chase calls without replacing the decision or motion.
var observing := false
var chase: Dictionary = {}


func observed_chase(delta: float) -> Dictionary:
	chase = {"queries": []}
	observing = true
	_boss_move(delta)
	observing = false
	chase["velocity"] = xz(boss_body.velocity)
	var contacts: Array = []
	for i in range(boss_body.get_slide_collision_count()):
		contacts.append(collision_data(boss_body.get_slide_collision(i)))
	chase["contacts"] = contacts
	return chase


func nav_path(role: String, start: Vector3, finish: Vector3) -> PackedVector3Array:
	var path := super.nav_path(role, start, finish)
	if observing:
		chase.queries.append({"from": xz(start), "to": xz(finish), "path": points(path)})
	return path


func _nearest_closed_gate(start: Vector3) -> Vector3:
	var target := super._nearest_closed_gate(start)
	if observing:
		chase["fallback_target"] = xz(target)
	return target


func _boss_waypoint(start: Vector3, path: PackedVector3Array) -> Vector3:
	var target := super._boss_waypoint(start, path)
	if observing:
		chase["selected_waypoint"] = xz(target)
	return target


func collision_data(collision: KinematicCollision3D) -> Dictionary:
	var bodies: Array = []
	for i in range(collision.get_collision_count()):
		var collider := collision.get_collider(i)
		bodies.append({"body": str(collider.name) if collider is Node else null,
			"layer": collider.collision_layer if collider is CollisionObject3D else null,
			"point": xz(collision.get_position(i))})
	return {"bodies": bodies, "travel": xz(collision.get_travel())}


func sweep(from: Vector3, to: Vector3) -> Dictionary:
	var pose := boss_body.global_transform
	pose.origin = Vector3(from.x, pose.origin.y, from.z)
	var hit := KinematicCollision3D.new()
	var blocked := boss_body.test_move(pose, to - from, hit)
	return {"blocked": blocked, "collision": collision_data(hit) if blocked else null}


func describe_path(from: Vector3, to: Vector3, gate: RID) -> Dictionary:
	var map: RID = maps["boss"]
	var request := NavigationPathQueryParameters3D.new()
	request.map = map
	request.start_position = from
	request.target_position = to
	var result := NavigationPathQueryResult3D.new()
	NavigationServer3D.query_path(request, result)
	return {"from": xz(from), "to": xz(to),
		"projected_from": xz(NavigationServer3D.map_get_closest_point(map, from)),
		"projected_to": xz(NavigationServer3D.map_get_closest_point(map, to)),
		"from_owner_valid": NavigationServer3D.map_get_closest_point_owner(map, from).is_valid(),
		"path": points(nav_path("boss", from, to)), "metadata_path": points(result.path),
		"uses_gate_link": result.path_rids.has(gate)}


func xz(point3: Vector3) -> Array:
	return [point3.x, point3.z]


func points(path: PackedVector3Array) -> Array:
	var result: Array = []
	for point3 in path:
		result.append(xz(point3))
	return result
