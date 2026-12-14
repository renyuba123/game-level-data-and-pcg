extends "res://full_pcg/godot/replay_combat_level.gd"

## Candidate for dedicated navigation acceptance. The existing batch and replay
## entry points keep their historical level class and engine identity.
const NAVIGATION_IMPLEMENTATION := "godot-boss-navigation/2"
const BOSS_MERGE_FACTOR := 0.01


func load_package(path: String) -> bool:
	if not super.load_package(path):
		return false
	NavigationServer3D.map_set_merge_rasterizer_cell_scale(maps["boss"], BOSS_MERGE_FACTOR)
	return true
