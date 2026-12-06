"""Integer mutation quotas with cumulative discrepancy carried within each phase."""
from random import Random

SCALES = ("large","medium","small")


def ledger(phases,generations,population,seed):
    if generations<1 or population<1 or not phases:
        raise ValueError("positive budget required")
    ends = [p["end"] for p in phases]
    if ends!=sorted(set(ends)) or ends[0]<=0:
        raise ValueError("invalid phase boundaries")
    rows = []
    for index,phase in enumerate(phases):
        weights = phase["weights"]
        if len(weights)!=3 or min(weights)<0 or sum(weights)!=100:
            raise ValueError("invalid mutation weights")
        # Rounded proportional endpoints (ties upward); very short runs can skip a phase.
        start = ((2*ends[index-1]*generations+ends[-1])//(2*ends[-1])) if index else 0
        end = (2*ends[index]*generations+ends[-1])//(2*ends[-1])
        counts = [0,0,0]
        for g in range(start+1,end+1):
            slots = []
            for _ in range(population):
                total = sum(counts)+1
                kind = max(range(3),key=lambda i:weights[i]*total-100*counts[i])
                counts[kind]+=1
                slots.append(SCALES[kind])
            Random(f"{seed}:slots:{g}").shuffle(slots)
            rows.append({"generation":g,"phase":index+1,"weights":weights,"slots":slots,
                         "allocated":{s:slots.count(s) for s in SCALES},"evaluation_calls":0})
    return rows
