extends SceneTree

const ProbeLevel = preload("res://full_pcg/godot/navigation_v4/path_probe_level.gd")


func _initialize() -> void:
	call_deferred("_run")


func _run() -> void:
	var spec = JSON.parse_string(FileAccess.get_file_as_string(OS.get_environment("RATKING_PATH_STABILITY")))
	if not spec is Dictionary:
		push_error("Missing path-stability request")
		quit(2)
		return
	var archived = JSON.parse_string(FileAccess.get_file_as_string(spec.replay))
	var level := ProbeLevel.new()
	var goal: RefCounted
	if spec.get("policy_script", "") != "":
		var policy_script := load(spec.policy_script) as Script
		if policy_script == null or not policy_script.can_instantiate():
			level.free()
			quit(2)
			return
		goal = policy_script.new()
	level.windows = spec.windows
	level.protocol_override = archived.combat
	level.package_path = spec.package
	level.layout_scale = archived.layout_scale
	root.add_child(level)
	level.set_physics_process(false)
	if level.data.get("package_hash") != archived.package_hash:
		quit(2)
		return
	level.setup(archived.case)
	level.score_telemetry = true
	if not await level.await_navigation_ready():
		quit(2)
		return
	var hz := Engine.physics_ticks_per_second
	var dt := 1.0 / hz
	var samples: Array = []
	var inputs: Array = []
	var movement: Array = []
	var limit := int(spec.last_step) if spec.mode == "fixed" else ceili(float(level.combat.simulation.time_limit_s)*hz) + 2
	for i in range(limit):
		await physics_frame
		if i == int(spec.get("enable_at", 1)) - 1:
			level.policy_override = goal
		level.command = archived.inputs[i] if spec.mode == "fixed" else level.control(dt)
		level._physics_process(dt)
		samples.append(level.sample())
		inputs.append(level.command)
		movement.append(level.chase_observation)
		if level.result != "":
			break
	var file := FileAccess.open(spec.output, FileAccess.WRITE)
	if file == null:
		quit(2)
		return
	var schema: String = "combat-batch/godot-nav4" if spec.mode == "auto" else "phase68-path-replay/1"
	file.store_string(JSON.stringify({"schema": schema, "mode": spec.mode, "physics_hz": hz,
		"layout_scale": level.layout_scale, "package_hash": level.data.package_hash, "layout_hash": level.data.layout.layout_hash,
		"navigation_implementation": spec.implementation, "cache_key": spec.cache_key,
		"case": archived.case, "case_id": archived.case_id, "ability": archived.ability,
		"controls_version": archived.controls_version, "telemetry": archived.telemetry,
		"boss_merge_factor": NavigationServer3D.map_get_merge_rasterizer_cell_scale(level.maps["boss"]),
		"player_merge_factor": NavigationServer3D.map_get_merge_rasterizer_cell_scale(level.maps["player"]),
		"combat": level.combat, "result": level.result, "phase": level.phase, "duration_s": samples.size()*dt,
		"events": level.event_log, "frames": samples, "inputs": inputs, "navigation": movement, "windows": level.records,
		"policy_decisions": level.tactical_decisions}, "", true, true))
	file.close()
	level.free()
	quit(0)
