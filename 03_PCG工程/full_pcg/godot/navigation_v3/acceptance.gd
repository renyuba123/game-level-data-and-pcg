extends "res://full_pcg/godot/navigation_v2/acceptance.gd"

const TraceLevel = preload("res://full_pcg/godot/navigation_v3/waypoint_trace_level.gd")
const CandidateLevel = preload("res://full_pcg/godot/navigation_v3/combat_navigation_level.gd")


func make_level() -> Level:
	if spec.waypoint_mode == "candidate":
		return CandidateLevel.new()
	var observed := TraceLevel.new()
	observed.merge_factor = expected_boss_merge_factor()
	return observed


func expected_boss_merge_factor() -> float:
	return float(spec.boss_merge_factor)


func implementation_id() -> String:
	if level is CandidateLevel:
		return CandidateLevel.WAYPOINT_IMPLEMENTATION
	return "godot-boss-navigation/1" if is_equal_approx(expected_boss_merge_factor(), .1) else super.implementation_id()


func chase_details() -> Dictionary:
	if level is CandidateLevel:
		return {"selection": (level as CandidateLevel).waypoint_decision.duplicate(true)}
	return {"selection": (level as TraceLevel).diagnosis.duplicate(true)}
