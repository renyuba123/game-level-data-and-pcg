extends SceneTree

const AutoLevel = preload("res://full_pcg/godot/navigation_v3/auto_combat_level.gd")
const SCHEMA := "combat-batch/godot-nav3"


func _initialize() -> void:
	call_deferred("_run")


func _run() -> void:
	var spec = JSON.parse_string(FileAccess.get_file_as_string(OS.get_environment("RATKING_NAV3_BATTLE")))
	if not spec is Dictionary or spec.get("schema") != SCHEMA:
		push_error("Invalid nav3 battle request")
		quit(2)
		return
	var hz := Engine.physics_ticks_per_second
	var delta := 1.0 / hz
	var level := AutoLevel.new()
	level.protocol_override = spec.combat
	level.package_path = spec.package
	level.layout_scale = float(spec.layout_scale)
	root.add_child(level)
	level.set_physics_process(false)
	if level.data.get("package_hash") != spec.package_hash:
		push_error("Wrong nav3 layout package")
		quit(2)
		return
	level.setup(spec.case)
	level.score_telemetry = true
	if not await level.await_navigation_ready():
		push_error("Nav3 battle navigation failed to load")
		quit(2)
		return
	var frames: Array = []
	var inputs: Array = []
	var navigation: Array = []
	var limit := ceili(float(level.combat.simulation.time_limit_s) * hz) + 2
	for _step in range(limit):
		await physics_frame
		level.command = level.control(delta)
		level._physics_process(delta)
		frames.append(level.sample())
		inputs.append(level.command)
		navigation.append(level.chase_observation)
		if not level.result.is_empty():
			break
	if level.result.is_empty():
		push_error("Nav3 battle did not terminate within its configured time")
		quit(2)
		return
	var file := FileAccess.open(spec.output, FileAccess.WRITE)
	if file == null:
		push_error("Could not write nav3 battle evidence")
		quit(2)
		return
	file.store_string(JSON.stringify({"schema": SCHEMA, "case_id": spec.case.id, "cache_key": spec.cache_key,
		"navigation_implementation": AutoLevel.Navigation.WAYPOINT_IMPLEMENTATION,
		"package_hash": level.data.package_hash, "layout_hash": level.data.layout.layout_hash,
		"physics_hz": hz, "layout_scale": level.layout_scale, "duration_s": frames.size()*delta,
		"result": level.result, "phase": level.phase, "combat": level.combat, "case": spec.case,
		"controls_version": "direction-aim/2", "telemetry": "godot-score/1", "ability": spec.case.ability,
		"boss_merge_factor": NavigationServer3D.map_get_merge_rasterizer_cell_scale(level.maps["boss"]),
		"player_merge_factor": NavigationServer3D.map_get_merge_rasterizer_cell_scale(level.maps["player"]),
		"events": level.event_log, "frames": frames, "inputs": inputs, "navigation": navigation,
		"policy_decisions": level.tactical_decisions}, "", true, true))
	file.close()
	level.free()
	quit(0)
