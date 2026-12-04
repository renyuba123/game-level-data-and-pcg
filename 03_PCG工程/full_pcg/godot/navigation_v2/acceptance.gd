extends SceneTree

const Level = preload("res://full_pcg/godot/navigation_v2/acceptance_level.gd")
const HZ := 60
const DT := 1.0 / HZ
const MAX_TICKS := 232

var level: Level
var spec: Dictionary
var gate_id: String
var tick := 0
var checks := {}
var geometry := {}
var tracks := {}


func _initialize() -> void:
	call_deferred("_run")


func make_level() -> Level:
	return Level.new()


func expected_boss_merge_factor() -> float:
	return 0.01


func implementation_id() -> String:
	return level.NAVIGATION_IMPLEMENTATION


func chase_details() -> Dictionary:
	return {}


func _step() -> void:
	await physics_frame
	tick += 1
	level.tick = tick
	level.elapsed_s = tick * DT


func xz(v: Vector3) -> Array:
	return [v.x, v.z]


func flat(v: Vector3) -> Vector3:
	return Vector3(v.x, 0, v.z)


func vec(v: Array) -> Vector3:
	return Vector3(v[0], 0, v[1])


func place(body: CharacterBody3D, at: Vector3) -> void:
	body.position = Vector3(at.x, body.position.y, at.z)
	body.velocity = Vector3.ZERO


func input(direction: Vector3, held: bool) -> void:
	level.command = {"move_direction": xz(direction), "aim": false, "interact": held}


func event_step(kind: String) -> int:
	for event in level.event_log:
		if event.kind == kind and event.data.get("id") == gate_id:
			return int(event.step)
	return -1


func track(name: String, body: CharacterBody3D) -> void:
	if not tracks.has(name):
		tracks[name] = []
	tracks[name].append({"tick": tick, "xz": xz(body.position)})


func role_state(role: String, id: String) -> Dictionary:
	var map: RID = level.maps[role]
	var link := level.links.get(role + ":" + id) as NavigationLink3D
	var state := {"map_iteration": NavigationServer3D.map_get_iteration_id(map),
		"merge_factor": NavigationServer3D.map_get_merge_rasterizer_cell_scale(map),
		"link_exists": link != null, "node_enabled": false, "server_enabled": false, "link_iteration": 0}
	if link != null:
		state.node_enabled = link.enabled
		state.server_enabled = NavigationServer3D.link_get_enabled(link.get_rid())
		state.link_iteration = NavigationServer3D.link_get_iteration_id(link.get_rid())
	return state


func path_check(role: String, from: Vector3, to: Vector3, id: String) -> Dictionary:
	var request := NavigationPathQueryParameters3D.new()
	request.map = level.maps[role]
	request.start_position = from
	request.target_position = to
	var info := NavigationPathQueryResult3D.new()
	NavigationServer3D.query_path(request, info)
	var link := level.links.get(role + ":" + id) as NavigationLink3D
	var projected := NavigationServer3D.map_get_closest_point(request.map, to)
	var points: Array = []
	for p in level.nav_path(role, from, to):
		points.append(xz(p))
	return {"from": xz(from), "to": xz(to), "projected_from": xz(NavigationServer3D.map_get_closest_point(request.map, from)),
		"projected_to": xz(projected), "path": points,
		"reaches_target": not points.is_empty() and vec(points[-1]).distance_to(projected) < .001,
		"uses_link": link != null and info.path_rids.has(link.get_rid())}


func sweep(body: CharacterBody3D, from: Vector3, to: Vector3) -> Dictionary:
	var pose := body.global_transform
	pose.origin = Vector3(from.x, pose.origin.y, from.z)
	var hit := KinematicCollision3D.new()
	var blocked := body.test_move(pose, to - from, hit)
	var contacts: Array = []
	if blocked:
		for i in range(hit.get_collision_count()):
			var collider := hit.get_collider(i)
			if collider is CollisionObject3D:
				contacts.append({"name": str(collider.name), "layer": collider.collision_layer})
	return {"blocked": blocked, "contacts": contacts}


func through_path(query: Dictionary) -> bool:
	return query.reaches_target and query.uses_link


func snapshot(label: String, include_sweeps := true, reverse_boss_sweep := false) -> Dictionary:
	var state := {"tick": tick, "roles": {}, "paths": {}, "sweeps": {},
		"opened": level.gates.has(gate_id) and level.gates[gate_id].opened}
	for role in ["player", "boss"]:
		var link: NavigationLink3D = level.links[role + ":" + gate_id]
		var body: CharacterBody3D = level.player_body if role == "player" else level.boss_body
		state.roles[role] = role_state(role, gate_id)
		state.paths[role] = {"forward": path_check(role, link.start_position, link.end_position, gate_id),
			"reverse": path_check(role, link.end_position, link.start_position, gate_id)}
		if include_sweeps:
			var reverse: bool = reverse_boss_sweep and role == "boss"
			state.sweeps[role] = sweep(body, link.end_position if reverse else link.start_position,
				link.start_position if reverse else link.end_position)
	geometry[label] = state
	return state


func boss_track(name: String, frames: int) -> void:
	track(name, level.boss_body)
	for _i in range(frames):
		await _step()
		level._boss_move(DT)
		track(name, level.boss_body)
		tracks[name][-1]["waypoint"] = xz(level.selected_waypoint)
		var collisions: Array = []
		for i in range(level.boss_body.get_slide_collision_count()):
			var body := level.boss_body.get_slide_collision(i).get_collider()
			if body is Node:
				collisions.append(str(body.name))
		tracks[name][-1]["contacts"] = collisions
		tracks[name][-1].merge(chase_details())


func player_walk(name: String, from: Vector3, to: Vector3) -> void:
	input((to - from).normalized(), false)
	track(name, level.player_body)
	for _i in range(ceili(from.distance_to(to) / (float(level.combat.player.speed_mps) * DT))):
		await _step()
		level._player_move(DT)
		level._interact(DT)
		track(name, level.player_body)


func original_smash() -> bool:
	input(Vector3.ZERO, false)
	for _i in range(115):
		await _step()
		level._boss_smash(DT)
		level._interact(DT)
		if spec.mode == "through" and level.squeeze_open_id == "" and not level.gates[gate_id].opened:
			var body: StaticBody3D = level.gates[gate_id].player_block
			for child in body.get_children():
				if child is CollisionShape3D and not child.disabled:
					checks["squeeze_resealed_before_smash"] = true
		if level.gates[gate_id].opened:
			return true
		if level.smash_id != gate_id:
			return false
	return false


func door_both_links(state: Dictionary) -> bool:
	for role in ["player", "boss"]:
		if not state.roles[role].server_enabled or not through_path(state.paths[role].forward) or not through_path(state.paths[role].reverse):
			return false
	return true


func door_closed_boss(state: Dictionary) -> bool:
	var hit: Dictionary = state.sweeps.boss
	var hit_gate := false
	for contact in hit.contacts:
		if contact.name == gate_id or contact.name == gate_id + "_boss":
			hit_gate = true
	return not state.opened and not state.roles.boss.server_enabled and hit_gate \
		and not state.paths.boss.forward.uses_link and not state.paths.boss.reverse.uses_link


func normal() -> void:
	var state := snapshot("initial")
	checks["normal_paths_and_sweeps"] = door_both_links(state) and not state.sweeps.player.blocked and not state.sweeps.boss.blocked
	var player_link: NavigationLink3D = level.links["player:" + gate_id]
	var boss_link: NavigationLink3D = level.links["boss:" + gate_id]
	place(level.player_body, player_link.start_position)
	await player_walk("player_walk", player_link.start_position, player_link.end_position)
	place(level.boss_body, boss_link.start_position)
	place(level.player_body, boss_link.end_position)
	await boss_track("boss_chase", 49)
	checks["no_smash_or_open"] = event_step("smash_start") < 0 and event_step("portal_open") < 0


func smashable() -> void:
	var player_link: NavigationLink3D = level.links["player:" + gate_id]
	var boss_link: NavigationLink3D = level.links["boss:" + gate_id]
	var start := vec(spec.boss_xz)
	var target := vec(spec.player_xz)
	var initial := snapshot("closed")
	checks["initial_boss_blocked"] = door_closed_boss(initial)
	if spec.mode == "through":
		checks["initial_player_squeeze_required"] = initial.sweeps.player.blocked and initial.roles.player.server_enabled
		checks["squeeze_resealed_before_smash"] = false
		place(level.player_body, player_link.start_position)
		input(Vector3.ZERO, true)
		for _i in range(55):
			await _step()
			level._interact(DT)
			if event_step("squeeze_end") >= 0:
				break
		await _step()
		var squeezing := snapshot("squeeze_open", true, true)
		checks["squeeze_player_only"] = event_step("squeeze_start") > 0 and event_step("squeeze_end") > event_step("squeeze_start") \
			and not squeezing.sweeps.player.blocked and door_closed_boss(squeezing)
		if not checks.squeeze_player_only:
			return
		await player_walk("player_squeeze", player_link.start_position, player_link.end_position)
	elif spec.mode == "break":
		checks["initial_player_blocked"] = initial.sweeps.player.blocked and not initial.roles.player.server_enabled \
			and not initial.paths.player.forward.uses_link and not initial.paths.player.reverse.uses_link
		place(level.player_body, player_link.start_position)
		input(Vector3.ZERO, true)
		for _i in range(8):
			await _step()
			level._interact(DT)
		var still_closed := snapshot("after_player_interaction")
		checks["player_cannot_open_break"] = not still_closed.opened and still_closed.sweeps.player.blocked and event_step("portal_open") < 0
	place(level.boss_body, start)
	place(level.player_body, target)
	await _step()
	geometry["initial_chase"] = path_check("boss", flat(level.boss_body.position), flat(level.player_body.position), gate_id)
	checks["unchanged_boss_start"] = flat(level.boss_body.position).distance_to(start) < 0.000001
	var opened := await original_smash()
	geometry["open_command"] = {"tick": tick, "boss": role_state("boss", gate_id), "player": role_state("player", gate_id)}
	var smash_time := float(level.combat.portals.break_boss_smash_s if spec.mode == "break" else level.combat.portals.through_boss_smash_s)
	var elapsed := (event_step("portal_open") - event_step("smash_start")) * DT
	checks["native_smash_duration"] = opened and event_step("smash_start") > 0 and elapsed >= smash_time - 1e-8 and elapsed <= smash_time + DT + 1e-8
	if not checks.native_smash_duration:
		return
	await _step()
	var final := snapshot("open_synced", false)
	checks["opened_pair_synchronized"] = final.opened and door_both_links(final) \
		and final.roles.boss.map_iteration > initial.roles.boss.map_iteration and final.roles.boss.link_iteration > initial.roles.boss.link_iteration
	geometry["open_chase"] = path_check("boss", flat(level.boss_body.position), flat(level.player_body.position), gate_id)
	checks["chase_reaches_through_gate"] = through_path(geometry.open_chase)
	await boss_track("boss_chase", 58)
	if spec.mode == "break":
		place(level.boss_body, vec(spec.parking.boss))
		place(level.player_body, player_link.start_position)
		await _step()
		await player_walk("player_walk", player_link.start_position, player_link.end_position)


func window_ray(from: Vector3, to: Vector3, height: float) -> String:
	var ray := PhysicsRayQueryParameters3D.create(from + Vector3.UP * height, to + Vector3.UP * height, 1 | 64)
	var hit := level.get_world_3d().direct_space_state.intersect_ray(ray)
	return "" if hit.is_empty() else str(hit.collider.name)


func window() -> void:
	var player_link: NavigationLink3D = level.links["player:" + gate_id]
	var boss_link: NavigationLink3D = level.links["boss:" + gate_id]
	var normal_link: NavigationLink3D = level.links["boss:" + spec.alternate_normal]
	var initial := snapshot("window_held")
	checks["window_physically_closed"] = door_closed_boss(initial) and initial.sweeps.player.blocked
	checks["alternate_normal_route"] = through_path(path_check("boss", normal_link.start_position, normal_link.end_position, spec.alternate_normal))
	geometry["ballistic"] = {"opening_hit": window_ray(player_link.start_position, player_link.end_position, 1.15),
		"sill_hit": window_ray(player_link.start_position, player_link.end_position, .3),
		"lintel_hit": window_ray(player_link.start_position, player_link.end_position, 2.1)}
	checks["ballistic_aperture"] = geometry.ballistic.opening_hit == "" and geometry.ballistic.sill_hit == gate_id + "_frame" \
		and geometry.ballistic.lintel_hit == gate_id + "_frame"
	place(level.player_body, player_link.start_position)
	input(Vector3.ZERO, true)
	await _step()
	level._interact(DT)
	track("player_vault", level.player_body)
	input(Vector3.ZERO, false)
	for _i in range(60):
		await _step()
		level._player_move(DT)
		level._interact(DT)
		track("player_vault", level.player_body)
		if level.vault_id == "":
			break
	checks["native_vault_completed"] = event_step("vault_start") > 0 and event_step("vault_end") > event_step("vault_start") and event_step("vault_blocked") < 0
	place(level.player_body, vec(spec.parking.player))
	place(level.boss_body, boss_link.start_position)
	for _i in range(115):
		await _step()
		level._boss_smash(DT)
	place(level.boss_body, vec(spec.parking.boss))
	await _step()
	var final := snapshot("window_after_vault")
	checks["window_stays_boss_blocked"] = door_closed_boss(final) and final.sweeps.player.blocked \
		and event_step("portal_open") < 0 and event_step("smash_start") < 0


func save() -> void:
	var out := FileAccess.open(spec.output, FileAccess.WRITE)
	if out == null:
		quit(2)
		return
	var doc := {"schema": spec.schema, "case": spec.case, "portal": gate_id, "package_hash": level.data.get("package_hash"),
		"navigation_implementation": implementation_id(), "engine": Engine.get_version_info().string,
		"physics_hz": HZ, "physics_frames": tick, "checks": checks, "geometry": geometry, "tracks": tracks,
		"events": level.event_log}
	out.store_string(JSON.stringify(doc, "", true, true))
	out.close()
	quit(0 if tick <= MAX_TICKS else 2)


func _run() -> void:
	var parsed = JSON.parse_string(FileAccess.get_file_as_string(OS.get_environment("RATKING_NAV_ACCEPT")))
	if not parsed is Dictionary or parsed.get("schema") != "phase68-navigation-acceptance/1":
		quit(2)
		return
	spec = parsed
	gate_id = spec.portal
	Engine.physics_ticks_per_second = HZ
	level = make_level()
	level.package_path = spec.package
	level.layout_scale = spec.layout_scale
	level.protocol_override = spec.combat
	root.add_child(level)
	level.set_physics_process(false)
	level.native_boss = true
	checks["frozen_package"] = level.data.get("package_hash") == spec.package_hash
	if not checks.frozen_package:
		save()
		return
	place(level.player_body, vec(spec.parking.player))
	place(level.boss_body, vec(spec.parking.boss))
	for map in level.maps.values():
		NavigationServer3D.map_set_use_async_iterations(map, false)
		NavigationServer3D.map_force_update(map)
	checks["navigation_ready"] = false
	for i in range(8):
		await _step()
		if i < 1:
			continue
		var ready := true
		for role in ["player", "boss"]:
			var link: NavigationLink3D = level.links[role + ":" + gate_id]
			ready = ready and NavigationServer3D.map_get_closest_point_owner(level.maps[role], link.start_position).is_valid()
		if ready:
			checks.navigation_ready = true
			break
	geometry["engine_settings"] = {"player": role_state("player", gate_id), "boss": role_state("boss", gate_id)}
	checks["merge_factors"] = is_equal_approx(geometry.engine_settings.boss.merge_factor, expected_boss_merge_factor()) \
		and is_equal_approx(geometry.engine_settings.player.merge_factor, 0.1)
	if checks.navigation_ready and checks.merge_factors:
		match spec.mode:
			"normal": await normal()
			"window": await window()
			_: await smashable()
	save()
