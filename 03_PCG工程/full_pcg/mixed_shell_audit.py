"""Geometry-only proof that V1-style local operations chain on the explicit shell."""

from collections import Counter
from pathlib import Path

from shapely.geometry import shape

from .common import ROOT, digest, read, write
from .mixed_shell import LOCAL, propose
from .multiscale_audit import WORKSPACE, sha, static_package
from .multiscale_verify import east_clearance_loop
from .shell_genome_v2 import realize
from .single_parent.experiment import writer_lock


CONFIG = ROOT/"configs/phase72_multiscale_nav4.json"
OUTPUT = WORKSPACE/"geometry/phase72_mixed_shell_v1"
LOCAL_REQUESTS = ("merge","split","move_partition","shift_opening","seal_connection","restore_connection")


def run():
    config = read(CONFIG)
    source = WORKSPACE/"geometry"/config["geometry_run"]
    request_max = len(config["parents"])*(sum(map(len,config["mixed_sequences"]))*config["sequence_replicates"]+len(LOCAL_REQUESTS))
    if request_max!=config["mixed_request_cap"]:
        raise ValueError("unexpected mixed geometry budget")
    registration = {"config_sha256":sha(CONFIG),"geometry_registration_sha256":sha(source/"registration.json"),
                    "source_sha256":{k:sha(ROOT/"full_pcg"/k) for k in ("mixed_shell.py","mixed_shell_audit.py","shell_genome_v2.py")},
                    "max_requests":request_max,"max_attempts":config["attempt_limit"]}

    def request(identity, tag, step, operation, current):
        key = f"{config['mixed_seed']}:{identity}:{tag}:{step}"
        case = f"{identity}/{tag}/{step}"
        record = {"id":case,"root":identity,"chain":tag,"step":step,"operator":operation}
        if current is None:
            rows.append(record | {"status":"blocked_dependency","attempts":0})
            return None
        parent,genome,packet = current
        child,new,details = propose(genome,packet,operation,key,config["attempt_limit"])
        row = record | {"parent_id":parent, "parent_package_hash":packet["package_hash"]} | details
        if not new:
            rows.append(row | {"status":"rejected"})
            return None
        before,after = packet["layout"],new["layout"]
        delta = shape(before["floor"]).symmetric_difference(shape(after["floor"])).area
        if operation not in ("wing_resize","envelope_reshape") and (delta>1e-6 or child["macro"]!=genome["macro"]):
            raise ValueError("local_or_regional_edit_lost_macro:"+case)
        if child["origin"]!=genome["origin"] or realize(child)["package_hash"]!=new["package_hash"]:
            raise ValueError("mixed_descendant_or_replay_mismatch:"+case)
        if not east_clearance_loop(after):
            raise ValueError("mixed_child_lost_actual_loop:"+case)
        rows.append(row | {"status":"valid","package_hash":new["package_hash"],"layout_hash":after["layout_hash"],
                           "shell_delta_m2":delta,"static":static_package(new)})
        write(OUTPUT/"genomes"/(case.replace("/","_")+".json"),child)
        return case,child,new

    rows, finished = [], Counter()
    with writer_lock(OUTPUT):
        index = OUTPUT/"registration.json"
        if index.exists() and read(index)!=registration:
            raise ValueError("mixed registration changed")
        write(index,registration)
        for identity in config["parents"]:
            seed = read(source/"parents"/f"{identity}.json")
            base = realize(seed["genome"])
            if base["package_hash"]!=seed["package_hash"]:
                raise ValueError("root migration changed")
            original = identity,seed["genome"],base
            for route,chain in enumerate(config["mixed_sequences"]):
                for replicate in range(config["sequence_replicates"]):
                    current = original
                    for i,operator in enumerate(chain):
                        current = request(identity,f"chain{route}-{replicate}",i,operator,current)
                    finished[route] += current is not None
            sealed = None
            for i,operator in enumerate(LOCAL_REQUESTS):
                current = sealed if operator=="restore_connection" else original
                result = request(identity,"coverage",i,operator,current)
                if operator=="seal_connection":
                    sealed = result
        verified = [r for r in rows if r["status"]=="valid"]
        covered = {r["operation"][0] for r in verified if "operation" in r}
        gate = len(rows)==request_max and all(finished[i]>0 for i in range(len(config["mixed_sequences"]))) and set(LOCAL)<=covered
        report = {"registration_sha256":sha(index),"passed":gate,"rows":rows,"requests":len(rows),
                  "completed_chains":dict(finished),"status":dict(Counter(r["status"] for r in rows)),
                  "covered_local":sorted(covered),"rebuilds":len(verified)}
        write(OUTPUT/"compatibility.json",report)
        print(f"Mixed geometry {report['status']}; chains {dict(finished)}; local {sorted(covered)}; gate {gate}",flush=True)
        if not gate:
            raise ValueError("mixed compatibility gate failed")


if __name__=="__main__":
    run()
