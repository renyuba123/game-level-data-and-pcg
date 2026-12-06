"""Map integer quotas to single-parent calls. Simulation has no evaluation callback."""
from collections import Counter
from random import Random

from .coarse_schedule import SCALES, ledger
from .coarse_shell import OPS, propose as regional
from .mixed_shell import propose as local


def slots(config, pools, generations, population):
    for scale in SCALES:
        if not pools.get(scale):
            raise ValueError("empty_operator_pool:"+scale)
    if pools.get("random_immigrant_slots",0):
        raise ValueError("immigrants require a separately registered control")
    for row in ledger(config["phases"],generations,population,config["seed"]):
        for i,scale in enumerate(row["slots"]):
            key = f"{config['seed']}:{generations}:{row['generation']}:{i}"
            yield {"generation":row["generation"],"slot":i,"scale":scale,"key":key,
                   "operator":Random(key).choice(pools[scale])}


def execute(slot,genome,packet,registration,metrics):
    op,key = slot["operator"],slot["key"]
    if op in OPS:
        return regional(genome,packet,op,key,registration["spec"]["attempt_limit"],
                        registration["xor_floor"],registration["aligned_floor"],metrics)
    return local(genome,packet,op,key,registration["spec"]["attempt_limit"])


def simulate(config,pools,generations=20,population=8):
    planned = list(slots(config,pools,generations,population))
    rows = []
    for g in range(1,generations+1):
        dispatched = [r for r in planned if r["generation"]==g]
        rows.append({"generation":g,"dispatched":dict(Counter(r["scale"] for r in dispatched)),
                     "operators":dict(Counter(r["operator"] for r in dispatched)),"slots":dispatched})
    return {"requests":len(planned),"real_evaluations":0,"generations":rows}
