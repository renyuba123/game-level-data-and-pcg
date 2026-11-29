"""Measure one fixed-parent ordinary/novel edit pair per archived optimizer seed."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from random import Random
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from combat_pcg.contracts import require
from combat_pcg.godot_batch import file_hash
from combat_pcg.scoring import default_config
from full_pcg.common import digest, read, write
from full_pcg.shell_genome import realize
from full_pcg.shell_pilot import evaluate_packet
from full_pcg.single_parent.credit import _point, workspace_gain
from full_pcg.single_parent.experiment import RunLog, implementation, runtime_summary, writer_lock
from full_pcg.single_parent.operators import edit
from full_pcg.single_parent.reference_cache import load, seed_reference
from full_pcg.single_parent.run import evaluate_cohort
from full_pcg.viewer.archive import Archive


def prepare(shadow, archives):
    cases = []
    for group in shadow["runs"]:
        archive = Archive(archives / group["run"])
        generations, rows = archive.arms["genetic"]
        for a in group["attempts"]:
            proposed = a["bounded_novel_edit"]
            if not proposed["layout_hash"]:
                continue
            observed = rows[a["occurrence"]]
            parent = rows[a["suggested_parent"] or a["original_parent"]]
            rng = Random(observed["random_key"])
            rng.choices([parent], k=1)
            control, packet = edit(parent, archive.packet(parent["layout_hash"]), rng, archive.config)
            if not packet or packet["layout"]["layout_hash"] == proposed["layout_hash"]:
                continue
            novel = realize(proposed["genome"])
            require(novel["layout"]["layout_hash"] == proposed["layout_hash"], "shadow geometry changed")
            control_hash = packet["layout"]["layout_hash"]
            if parent["id"] == observed["parents"][0]:
                require(control_hash == observed["layout_hash"], "ordinary shadow edit drifted")
            front = [_point(rows[key]) for key in generations[a["generation"]-1].cumulative_pareto]
            cases.append({"optimizer_seed":archive.config["optimizer_seed"], "generation":a["generation"],
                          "slot":observed["id"], "parent":parent["id"], "parent_layout":parent["layout_hash"],
                          "source_config":archive.registration["config_hash"], "front":front,
                          "ordinary":control_hash, "novel":proposed["layout_hash"],
                          "ordinary_operations":control["operations"], "novel_attempts":proposed["attempts"],
                          "spec":archive.config, "packets":(packet,novel)})
            break
    return cases


def run(shadow_path, archives, output, godot, depthmap, workers):
    source = read(shadow_path)
    cases = prepare(source, archives)
    require(len(cases)==3, "need one preregistered geometry pair per optimizer seed")
    require(len({c[name] for c in cases for name in ("ordinary", "novel")})==6, "duplicate paired Layout")
    registrations = [read(archives/g["run"]/"registration.json") for g in source["runs"]]
    tools = {name: file_hash(path) for name, path in (("godot", godot), ("depthmap",depthmap))}
    scoring_hash = digest(default_config())
    code = implementation()
    require(all(r["scoring_hash"]==scoring_hash and r["implementation"]==code
                and all(r["tools"][key]==value for key,value in tools.items()) for r in registrations),
            "paired test requires the same engine, code and evaluator as the shadow-run archives")
    identity = {"schema":"topology-edit-pair/1", "shadow_sha256":file_hash(shadow_path),
                "tools":tools, "scoring_hash":scoring_hash, "code":code,
                "harness_sha256":file_hash(Path(__file__)), "official_requests":0,
                "cases":[{key:value for key,value in c.items() if key not in ("packets","spec")} for c in cases],
                "requests":6,"maximum_new_battles":72}
    with writer_lock(output):
        registry = output/"registration.json"
        if registry.exists():
            require(read(registry)==identity, "pair registration changed")
        else:
            write(registry,identity)
        log=RunLog(output)
        spec=cases[0]["spec"]
        shared=("combat","grid","layout_scale","scenario_seeds","policies","decision_variant","reference_cache")
        require(all(case["spec"][key]==spec[key] for case in cases for key in shared),
                "paired test uses different evaluation inputs")
        tables=load(spec["reference_cache"])
        batch=[]
        for case in cases:
            for label,packet in zip(("ordinary","novel"),case["packets"],strict=True):
                layout=packet["layout"]
                seed_reference(output/"space"/layout["layout_hash"],tables)
                batch.append(({"id":f"{case['optimizer_seed']}-{label}", "edit":label, "operations":[],
                               "layout_hash":layout["layout_hash"], "seed":layout["seed"]}, packet))
        recorded=[]
        with ThreadPoolExecutor(max_workers=workers) as pool:
            cohort=evaluate_cohort(batch,output,None,spec,godot,pool,{}, {},False,
                                   evaluate=partial(evaluate_packet,depthmap=depthmap,trace=log.span))
        for index, case in enumerate(cases):
            control, novel=cohort[2*index:2*index+2]
            gains=[workspace_gain(case["front"], row) for row in (control,novel)]
            paired={"optimizer_seed":case["optimizer_seed"],"parent_layout":case["parent_layout"],
                    "ordinary":control,"novel":novel,"marginal_hv":gains,"difference":gains[1]-gains[0]}
            recorded.append(paired)
            print(case["optimizer_seed"], "novel minus ordinary HV", paired["difference"], flush=True)
        write(output/"summary.json", {"pairs":recorded,"runtime":runtime_summary(output),"official_requests":0})


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shadow",dest="shadow_path",type=lambda path: Path(path).resolve(),required=True)
    for name in ("archives", "output", "godot", "depthmap"):
        parser.add_argument(f"--{name}",type=lambda path: Path(path).resolve(),required=True)
    parser.add_argument("--workers",type=int,choices=range(1,5),default=2)
    run(**vars(parser.parse_args()))
