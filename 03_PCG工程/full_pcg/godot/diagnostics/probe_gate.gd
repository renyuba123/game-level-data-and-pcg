extends SceneTree

const ProbeLevel = preload("res://full_pcg/godot/diagnostics/probe_gate_level.gd")
const HZ := 60
const MAX_TICKS := 228


func _initialize() -> void:
	call_deferred("_run")


func vec(xz: Array) -> Vector3:
	return Vector3(xz[0], 0, xz[1])


func snapshot(level, id: String, start: Vector3, target: Vector3, shift: Vector3) -> Dictionary:
	var portal: NavigationLink3D = level.links["boss:" + id]
	var role_state := {}
	for role in ["player", "boss"]:
		var link: NavigationLink3D = level.links[role + ":" + id]
		var map: RID = level.maps[role]
		role_state[role] = {"map_iteration": NavigationServer3D.map_get_iteration_id(map),
			"link_iteration": NavigationServer3D.link_get_iteration_id(link.get_rid()),
			"node_enabled": link.enabled, "server_enabled": NavigationServer3D.link_get_enabled(link.get_rid()),
			"cell_size": NavigationServer3D.map_get_cell_size(map),
			"merge_factor": NavigationServer3D.map_get_merge_rasterizer_cell_scale(map)}
	var shapes := {}
	for body in level.gates[id].bodies:
		for child in body.get_children():
			if child is CollisionShape3D:
				shapes[str(body.name)] = child.disabled
	var rid := portal.get_rid()
	var a := portal.start_position
	var b := portal.end_position
	return {"tick": level.tick, "roles": role_state, "opened": level.gates[id].opened,
		"shape_disabled": shapes, "anchor_sweep": level.sweep(a, b), "actual_sweep": level.sweep(start, target),
		"actual": level.describe_path(start, target, rid),
		"shifted": level.describe_path(start + shift, target, rid),
		"anchor_to_target": level.describe_path(a, target, rid),
		"anchors_forward": level.describe_path(a, b, rid), "anchors_reverse": level.describe_path(b, a, rid)}


func _run() -> void:
	var spec = JSON.parse_string(FileAccess.get_file_as_string(OS.get_environment("RATKING_NAVIGATION_PROBE")))
	if not spec is Dictionary or spec.get("schema") != "phase68-navigation-probe/1":
		push_error("Missing registered probe request")
		quit(2)
		return
	Engine.physics_ticks_per_second = HZ
	var level = ProbeLevel.new()
	level.package_path = spec.package
	level.layout_scale = spec.layout_scale
	level.protocol_override = spec.combat
	root.add_child(level)
	level.set_physics_process(false)
	var id: String = spec.portal
	if level.data.get("package_hash") != spec.package_hash or not level.gates.has(id):
		push_error("Wrong frozen package or gate")
		quit(2)
		return
	level.native_boss = true
	for rid in level.maps.values():
		NavigationServer3D.map_set_use_async_iterations(rid, false)
		NavigationServer3D.map_force_update(rid)
	var start := vec(spec.boss_xz)
	var target := vec(spec.player_xz)
	var shift := vec(spec.query_shift_xz)
	level.boss_body.position = start + Vector3.UP * level.boss_body.position.y
	level.player_body.position = target + Vector3.UP * level.player_body.position.y
	await physics_frame
	await physics_frame
	if NavigationServer3D.map_get_iteration_id(level.maps["boss"]) == 0 or not level._boss_at_gate_approach(id, spec.portal_geometry):
		push_error("Navigation or the registered Boss gate approach is unavailable")
		quit(2)
		return
	var checks := {"closed": snapshot(level, id, start, target, shift)}
	var trace := []
	var open_tick := -1
	var delta := 1.0 / HZ
	for i in range(1, MAX_TICKS + 1):
		await physics_frame
		level.tick = i
		level.elapsed_s = i * delta
		if open_tick < 0:
			# Hold the archived approach position during the original smash timer.
			level._boss_smash(delta)
			if level.gates[id].opened:
				open_tick = i
				checks["open_command"] = snapshot(level, id, start, target, shift)
			continue
		if i - open_tick <= 2:
			checks["after_%d" % (i - open_tick)] = snapshot(level, id, start, target, shift)
		var before: Array = level.xz(level.boss_body.position)
		var chase: Dictionary = level.observed_chase(delta)
		trace.append({"tick": i, "before": before, "after": level.xz(level.boss_body.position), "chase": chase})
	checks["final"] = snapshot(level, id, start, target, shift)
	var out := FileAccess.open(spec.output, FileAccess.WRITE)
	if out == null:
		push_error("Cannot save probe observations")
		quit(2)
		return
	out.store_string(JSON.stringify({"schema": spec.schema, "case": spec.case, "portal": id,
		"package_hash": level.data.package_hash, "engine": Engine.get_version_info().string,
		"physics_hz": HZ, "combat_ticks": MAX_TICKS, "open_tick": open_tick, "events": level.event_log,
		"checks": checks, "trace": trace}, "", true, true))
	out.close()
	quit(0)
