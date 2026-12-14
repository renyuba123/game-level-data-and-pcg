extends SceneTree
# Isolated replay. Do not change either body or the production runner.
class ContactLevel extends "res://full_pcg/godot/navigation_v4/path_probe_level.gd":
	var watch: Array
	var entry: Dictionary

	func _player_move(delta: float) -> void:
		if tick in watch:
			entry = {"step": tick, "player_before": xz(player_body.position),
				"boss_before": xz(boss_body.position)}
		super._player_move(delta)
		if tick in watch:
			entry.player_after = xz(player_body.position)
			entry.player_slides = slides(player_body)

	func slides(body: CharacterBody3D) -> Array:
		var rows := []
		for i in body.get_slide_collision_count():
			var h := body.get_slide_collision(i)
			rows.append({"travel": xz(h.get_travel()), "normal": xz(h.get_normal()),
				"depth": h.get_depth(), "body": str(h.get_collider().name)})
		return rows

	func _boss_waypoint(start: Vector3, path: PackedVector3Array) -> Vector3:
		var target := super._boss_waypoint(start, path)
		if tick in watch:
			entry.start = xz(start)
			entry.target = xz(target)
			entry.margin = boss_body.safe_margin
			var h := KinematicCollision3D.new()
			entry.recovered = boss_body.test_move(boss_body.global_transform, Vector3.ZERO, h, boss_body.safe_margin, true)
			entry.zero_motion_travel = xz(h.get_travel())
			if entry.recovered:
				entry.collider = str(h.get_collider().name)
				entry.normal = xz(h.get_normal())
		return target

	func _boss_move(delta: float) -> void:
		super._boss_move(delta)
		if tick in watch:
			entry.after = xz(boss_body.position)
			entry.slides = slides(boss_body)
			entry.position_delta = xz(boss_body.get_position_delta())
			records.append(entry)

func _initialize() -> void:
	call_deferred("_run")

func _run() -> void:
	var spec: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(OS.get_environment("RATKING_PATH_STABILITY")))
	var old: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(spec.replay))
	var level := ContactLevel.new()
	for watched in spec.watch:
		level.watch.append(int(watched))
	level.protocol_override = old.combat
	level.package_path = spec.package
	level.layout_scale = old.layout_scale
	root.add_child(level)
	level.set_physics_process(false)
	level.setup(old.case)
	level.score_telemetry = true
	if not await level.await_navigation_ready():
		quit(2)
		return
	level.policy_override = load(spec.policy_script).new()
	var frames := []
	var nav := []
	for i in int(spec.last_step):
		await physics_frame
		level.command = old.inputs[i]
		level._physics_process(1.0 / Engine.physics_ticks_per_second)
		frames.append(level.sample())
		nav.append(level.chase_observation)
	var file := FileAccess.open(spec.output, FileAccess.WRITE)
	file.store_string(JSON.stringify({"records":level.records,"frames":frames,"navigation":nav,"events":level.event_log}, "", true, true))
	file.close()
	level.free()
	quit(0)
