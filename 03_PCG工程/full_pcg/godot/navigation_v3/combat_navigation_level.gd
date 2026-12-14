extends "res://full_pcg/godot/navigation_v2/acceptance_level.gd"

const WAYPOINT_IMPLEMENTATION := "godot-boss-navigation/3"
const PLAYER_SWEEP_MARGIN_M := 0.005

var waypoint_decision := {}


func _boss_waypoint(start: Vector3, path: PackedVector3Array) -> Vector3:
	selected_waypoint = select_waypoint(start, path)
	return selected_waypoint


func select_waypoint(start: Vector3, path: PackedVector3Array) -> Vector3:
	var lookahead := 2.0 * layout_scale
	var player_ground := Vector3(player_body.position.x, 0, player_body.position.z)
	for i in range(path.size() - 1, -1, -1):
		var motion := path[i] - start
		var length := motion.length()
		if length <= .01 or length > lookahead:
			continue
		var player_endpoint := i == path.size() - 1 and path[i].distance_to(player_ground) <= float(combat.boss.grab_range_m)
		var hit: KinematicCollision3D = KinematicCollision3D.new() if player_endpoint else null
		if not boss_body.test_move(boss_body.transform, motion, hit):
			waypoint_decision = {"reason": "clear_sweep", "path_index": i}
			return path[i]
		if hit == null or not hits_only_player(hit):
			continue
		# The Player occupies the goal. Keep only the safe travel along the same
		# segment, and confirm it using the real capsule and its original mask.
		var direction := motion / length
		var available := clampf(hit.get_travel().dot(direction) - PLAYER_SWEEP_MARGIN_M, 0.0, length)
		if available <= .01:
			waypoint_decision = {"reason": "player_contact_stop", "safe_prefix_m": available}
			return start
		var prefix := direction * available
		if not boss_body.test_move(boss_body.transform, prefix):
			waypoint_decision = {"reason": "player_sweep_prefix", "safe_prefix_m": available}
			return start + prefix
	for point3 in path:
		if point3.distance_to(start) > .05:
			waypoint_decision = {"reason": "native_fallback"}
			return point3
	waypoint_decision = {"reason": "hold"}
	return start


func hits_only_player(hit: KinematicCollision3D) -> bool:
	if hit.get_collision_count() == 0:
		return false
	for i in range(hit.get_collision_count()):
		if hit.get_collider(i) != player_body:
			return false
	return true
