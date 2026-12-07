"""Versioned mutation dispatch for the Phase 7.3 comparison."""
from . import constrained_shell, mixed_shell
from .multiscale_audit import layout_signature, static_package
from .multiscale_verify import east_clearance_loop


def dispatch(slot, genome, packet, registration, seen, used_directions, ancestors=()):
    """Execute one logical slot, with at most one pre-generation substitution."""
    planned = slot["operator"]
    scale = slot["scale"]
    actual = planned
    replacement = None
    if planned in constrained_shell.OPS:
        available = constrained_shell.applicability(genome, packet["layout"], planned, used_directions)
        if not available and planned == "wing_reorientation":
            alternate = "macro_resampling"
            if constrained_shell.applicability(genome, packet["layout"], alternate, used_directions):
                actual = alternate
                replacement = "directions_exhausted"
        if not available and actual == planned:
            return None, None, {"status": "unavailable", "planned_scale": scale,
                                "planned_operator": planned, "actual_operator": None,
                                "replacement_reason": None, "attempts": 0}
    if actual in constrained_shell.OPS:
        child, result, detail = constrained_shell.propose(
            genome, packet, actual, slot["key"], registration, seen, used_directions, ancestors
        )
        attempts = detail.get("local_attempts", len(detail["trials"]))
    else:
        child, result, detail = mixed_shell.propose(genome, packet, actual, slot["key"], 8)
        attempts = detail["attempts"]
        if result:
            try:
                static_package(result)
                if not east_clearance_loop(result["layout"]):
                    raise ValueError("no_real_east_loop")
            except ValueError as error:
                detail.update(status="static_navigation", issue=str(error))
                child, result = None, None
            else:
                sig = layout_signature(result["layout"], .02)
                detail["signature"] = sig
                detail["status"] = ("ancestor_duplicate" if sig in ancestors else
                                    "duplicate" if sig in seen else "valid")
        else:
            detail["status"] = "unavailable" if attempts == 0 else "geometry_constraint"
    detail.update(planned_scale=scale, planned_operator=planned, actual_operator=actual,
                  replacement_reason=replacement, attempts=attempts)
    if attempts > 8:
        raise ValueError("attempt_limit")
    return child, result, detail
