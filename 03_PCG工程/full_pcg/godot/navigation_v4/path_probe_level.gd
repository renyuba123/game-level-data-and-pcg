extends "res://full_pcg/godot/navigation_v3/auto_combat_level.gd"

var windows: Array = []
var records: Array = []
var frozen: Dictionary = {}
var probe: Dictionary = {}
var policy_override: RefCounted


func _boss_move(delta: float) -> void:
	probe = {}
	for window in windows:
		if tick >= int(window.first) and tick <= int(window.last):
			probe = {"window": int(window.first), "step": tick}
			break
	super._boss_move(delta)
	if probe.is_empty():
		return
	probe["movement"] = chase_observation
	probe["player_after"] = xz(player_body.position)
	records.append(probe)


func nav_path(role: String, start: Vector3, finish: Vector3) -> PackedVector3Array:
	var first_chase: bool = observing and role == "boss" and chase_observation.route.is_empty()
	var capture := first_chase and not probe.is_empty()
	var raw := super.nav_path(role, start, finish)
	var selected := raw
	if first_chase and policy_override != null:
		selected = policy_override.call("route", self, start, finish, raw)
		var used := describe_route(start, selected)
		chase_observation.route["length_m"] = used.length_m
		chase_observation.route["points"] = selected.size()
		chase_observation.route["end_gap_m"] = null if selected.is_empty() else selected[-1].distance_to(finish)
	elif not observing and role == "boss" and policy_override != null:
		# The score's immediate contact estimate observes the active destination
		# without changing the state of the chase.
		selected = policy_override.call("route", self, start, finish, raw, false)
	if not capture:
		return selected
	var iteration := NavigationServer3D.map_get_iteration_id(maps["boss"])
	var links_now := boss_links()
	if not frozen.has(probe.window):
		frozen[probe.window] = {"from": start, "to": finish, "iteration": iteration, "links": links_now}
	var reference: Dictionary = frozen[probe.window]
	probe["iteration"] = iteration
	probe["boss_links"] = links_now
	probe["door_state_held"] = links_now == reference.links
	probe["navigation_iteration_held"] = iteration == reference.iteration
	probe["from"] = describe_position(start)
	probe["to"] = describe_position(finish)
	probe["native"] = describe_route(start, raw)
	probe["used"] = describe_route(start, selected)
	probe["fixed_start"] = describe_route(reference.from, super.nav_path(role, reference.from, finish))
	probe["fixed_target"] = describe_route(start, super.nav_path(role, start, reference.to))
	probe["fixed_endpoints"] = describe_route(reference.from, super.nav_path(role, reference.from, reference.to))
	if policy_override != null:
		probe["repair"] = policy_override.get("observation").duplicate(true)
	return selected


func point_coords(at: Vector3) -> Array:
	return xz(at)


func boss_links() -> Dictionary:
	var result_now := {}
	for key in links:
		if key.begins_with("boss:"):
			var link: NavigationLink3D = links[key]
			result_now[key] = [link.enabled, NavigationServer3D.link_get_enabled(link.get_rid()),
				NavigationServer3D.link_get_iteration_id(link.get_rid())]
	return result_now


func describe_position(at: Vector3) -> Dictionary:
	var projected := NavigationServer3D.map_get_closest_point(maps["boss"], at)
	var matches: Array[int] = []
	for i in range(data.navigation.boss.size()):
		var tri: Array = data.navigation.boss[i]
		var a := point(tri[0])
		var b := point(tri[1])
		var c := point(tri[2])
		var polygon := PackedVector2Array([Vector2(a.x,a.z), Vector2(b.x,b.z), Vector2(c.x,c.z)])
		var p := Vector2(projected.x, projected.z)
		if Geometry2D.is_point_in_polygon(p, polygon) or p.distance_squared_to(
			Geometry2D.get_closest_point_to_segment(p, polygon[0], polygon[1])) <= 1e-10 or p.distance_squared_to(
			Geometry2D.get_closest_point_to_segment(p, polygon[1], polygon[2])) <= 1e-10 or p.distance_squared_to(
			Geometry2D.get_closest_point_to_segment(p, polygon[2], polygon[0])) <= 1e-10:
			matches.append(i)
	return {"at": xz(at), "projection": xz(projected), "offset_m": projected.distance_to(at),
		"triangles": matches, "owner": NavigationServer3D.map_get_closest_point_owner(maps["boss"], at).is_valid()}


func describe_route(start: Vector3, route: PackedVector3Array) -> Dictionary:
	var length_m := 0.0
	var previous := start
	var vertices: Array = []
	for p in route:
		length_m += previous.distance_to(p)
		vertices.append(xz(p))
		previous = p
	return {"path": vertices, "length_m": length_m}
