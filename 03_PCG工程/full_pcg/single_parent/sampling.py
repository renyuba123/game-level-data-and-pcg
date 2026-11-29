"""Parent allocation for the Phase 4 research comparison."""

from random import Random

from full_pcg.shell_pilot import OBJECTIVES, crowding, pareto


def focused_slots(spec, generation):
    rng = Random(f"{spec['optimizer_seed']}:focused-slots:{generation}")
    return set(rng.sample(range(spec["population"]), spec["population"] * 3 // 4))


def focused_pool(records, survivors, archive):
    """Keep up to eight distinct layouts across current and historical fronts."""
    by_layout = {entry["layout_hash"]: entry for entry in archive}
    front_ids = [pareto(survivors), pareto(records.values())]
    selected = {}

    def add(row):
        key = row["layout_hash"]
        if key in by_layout and len(selected) < 8:
            selected.setdefault(key, by_layout[key])

    for ids in front_ids:
        if ids:
            for objective in OBJECTIVES:
                identity = min(ids, key=lambda i: (-records[i]["scores"][objective], i))
                add(records[identity])
    for ids in front_ids:
        rows = [records[i] for i in ids]
        if rows:
            spacing = crowding(rows)
            for row in sorted(rows, key=lambda r: (-spacing[r["id"]], r["id"])):
                add(row)
    return list(selected.values())


def fresh_front_parent(routine, archive, generation, rng):
    """Give one exploration request to a newly evaluated global front parent."""
    prefix = 'initial-' if generation == 1 else f'single-{generation - 1}-'
    fresh = [row for row in archive if row['rank'] == 1 and row['id'].startswith(prefix)]
    unused = [row for row in fresh if row['prior_requests'] == 0]
    candidates = unused or fresh
    meta = {'original_parent': routine['id'], 'fresh_front_count': len(fresh),
            'unused_count': len(unused), 'fallback': None}
    if not candidates:
        return routine, meta | {'fallback': 'no_new_front_parent'}
    chosen = rng.choices(candidates, weights=[row['weight'] for row in candidates], k=1)[0]
    return chosen | {'source': 'fresh_front', 'fallback': False}, meta
