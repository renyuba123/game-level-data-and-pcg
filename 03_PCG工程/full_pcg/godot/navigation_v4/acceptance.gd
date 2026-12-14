extends "res://full_pcg/godot/navigation_v3/acceptance.gd"

const StableLevel = preload("res://full_pcg/godot/navigation_v4/mechanism_level.gd")


func make_level() -> Level:
	return StableLevel.new()


func implementation_id() -> String:
	return StableLevel.Goal.VERSION


func chase_details() -> Dictionary:
	var stable := level as StableLevel
	return {"selection": stable.waypoint_decision.duplicate(true),
		"target_projection": stable.target_projection.observation.duplicate(true)}
