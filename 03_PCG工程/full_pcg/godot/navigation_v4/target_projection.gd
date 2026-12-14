extends RefCounted
## Stabilize only the player's off-mesh destination. The route is still queried
## from the Boss's actual position, and the Nav3 capsule selector still moves it.

const VERSION := "godot-boss-navigation/4"
const ON_MESH_M := 0.01
const PROJECTION_JUMP_M := 0.45
const SIDE_BIAS_M := 0.20
const CONTINUITY_LIMIT_M := 0.45
const END_TOLERANCE_M := 0.015

var last_map := RID()
var last_iteration := -1
var anchor: Vector3
var observation := {}


func route(level: Node, start: Vector3, finish: Vector3, raw: PackedVector3Array, update := true) -> PackedVector3Array:
	var map: RID = level.maps["boss"]
	var iteration := NavigationServer3D.map_get_iteration_id(map)
	var native := NavigationServer3D.map_get_closest_point(map, finish)
	var native_gap := native.distance_to(finish)
	var reach: float = float(level.combat.boss.grab_range_m)
	var used := native
	var choice := "nearest_projection"
	var result := raw
	if last_map == map and last_iteration == iteration and not raw.is_empty() and native_gap > ON_MESH_M:
		var change := anchor - native
		if change.length() > PROJECTION_JUMP_M:
			var direction := change.normalized()
			var alternative := NavigationServer3D.map_get_closest_point(map, finish + direction * SIDE_BIAS_M)
			var alternative_gap := alternative.distance_to(finish)
			var enough_clearance := alternative_gap <= minf(reach, native_gap + SIDE_BIAS_M)
			if alternative.distance_to(anchor) <= CONTINUITY_LIMIT_M and enough_clearance:
				var path := NavigationServer3D.map_get_path(map, start, alternative, true)
				var reaches_alternative := not path.is_empty() and path[-1].distance_to(alternative) <= END_TOLERANCE_M
				if reaches_alternative and path[-1].distance_to(finish) <= reach:
					result = path
					used = alternative
					choice = "continuous_offmesh_projection"
	if update:
		last_map = map
		last_iteration = iteration
		anchor = used
		observation = {"choice": choice, "native": level.point_coords(native), "used": level.point_coords(used),
			"native_gap_m": native_gap, "used_gap_m": used.distance_to(finish)}
	return result
