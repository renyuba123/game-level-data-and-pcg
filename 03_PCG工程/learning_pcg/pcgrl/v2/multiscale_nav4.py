"""Freeze and run the Phase 7.2 paired eight-child Nav4 trial."""

from argparse import ArgumentParser
from contextlib import contextmanager
from math import dist, isclose
from pathlib import Path
from time import perf_counter

import networkx as nx
from shapely.geometry import shape

from combat_pcg.contracts import require
from combat_pcg.shell_depthmap import analyze_floor, eye_obstacles
from combat_pcg.spatial import profile, state_distances
from full_pcg.common import ROOT, digest, read
from full_pcg.mixed_shell_audit import CONFIG, OUTPUT as MIXED
from full_pcg.multiscale_audit import OPERATORS, WORKSPACE, sha, static_package
from full_pcg.multiscale_verify import east_clearance_loop
from full_pcg.shell_genome import graph, realize as realize_legacy
from full_pcg.shell_genome_v2 import realize
from full_pcg.single_parent.experiment import writer_lock
from ...bandit.policy import reward, volume
from ...bandit.trial import publish
from ...evidence import AXES, verify_evidence
from . import nav4_evaluation as nav4
from .nav4_edit_tree import reuse_root_tree
from .nav4_tree_value import node_result
from . import nav3_full_score as scoring
from full_pcg.shell_pilot import dominates


OUT = WORKSPACE/"geometry/phase72_multiscale_nav4_v1"
DEPTHMAP = ROOT.parent/".tools/depthmapXcli_win64.exe"
STATES = ("initial","all_open")


def frozen_base(config):
    path = nav4.OUTPUT/"evaluation_protocol.json"
    frozen = read(path)
    require(sha(path)==config["legacy_nav4_protocol_sha256"],"Nav4 frozen protocol changed")
    candidate_path = nav4.nav4.OUTPUT/"candidate_protocol.json"
    candidate = read(candidate_path)
    # The old registration also hashes its V1 generator. The trial uses its
    # archived packages, while checking every live Nav4 and scoring dependency.
    require(sha(candidate_path)==frozen["navigation_candidate_sha256"]
            and nav4.nav4.candidate_protocol(nav4.nav4.registration())==candidate
            and read(nav4.nav4.OUTPUT/"mechanism_check.json")["passed"]
            and read(nav4.nav4.OUTPUT/"window_check.json")["passed"],"Nav4 candidate has changed")
    dependencies = frozen["engine_scripts"] | frozen["scoring_files"] | frozen["mechanism_screen_sha256"] | {
        "combat_pcg/scoring_config.json":frozen["scoring_config_sha256"],
        "learning_pcg/pcgrl/v2/nav3_full_score.py":frozen["scorer_adapter_sha256"]}
    require(all(sha(ROOT/k)==v for k,v in dependencies.items()),"frozen evaluation dependency changed")
    return frozen


def geometry_order(source, parent, label, lane):
    registration = read(source/"registration.json")
    # The actual Phase 7.1 iteration is slot group, then fixed trial index.
    groups = OPERATORS if lane=="A" else (label,)
    for group in groups:
        for trial in range(registration["spec"]["requests_per_operator_and_parent"]):
            yield source/"requests"/f"{parent}-{group}-{trial:02}-{lane}.json"


def select_candidate(source,parent,label,lane):
    inspected = []
    for path in geometry_order(source,parent,label,lane):
        row = read(path)
        require(row["parent_id"]==parent and row["arm"]==lane, "geometry archive identity differs")
        inspected.append({"id":row["id"],"sha256":sha(path),"status":row["status"],
                          "attempts":row["detail"]["attempts"],"failures":row["detail"]["failures"],
                          "generation_seconds":row["generation_seconds"]})
        if row["status"]=="valid":
            return row,inspected
    raise ValueError("pre-registered geometry offers exhausted:"+parent+"/"+label)


def register(config):
    gate = read(MIXED/"compatibility.json")
    require(gate["passed"] and gate["requests"]<=config["mixed_request_cap"],"mixed-geometry compatibility gate not passed")
    frozen = frozen_base(config)
    source = WORKSPACE/"geometry"/config["geometry_run"]
    geometry_registration = read(source/"registration.json")
    source_plan = read(nav4.SOURCE_RUN/"registration.json")
    source_config = read(nav4.SOURCE_RUN/"config_snapshot.json")
    old_nodes = {r["id"]:r for r in read(nav4.SOURCE_RUN/"edit_tree.json")["nodes"]}
    require(sha(DEPTHMAP)==source_plan["tools"]["depthmap"] and
            all(sha(ROOT/k)==source_plan["implementation"][k] for k in
                ("combat_pcg/shell_depthmap.py","combat_pcg/spatial.py","evolution/metrics.py")),
            "spatial engine or metric implementation changed")
    parents,pairs,nodes,archive_space = {},[],[],{}
    for parent in config["parents"]:
        base_packet = read(source/"parents"/f"{parent}.json")
        layout = base_packet["layout"]
        first = [p for p in frozen["pairs"] if p["node"]==parent]
        require(len(first)==12 and all(p["layout_hash"]==layout["layout_hash"] for p in first),
                "phase 7.1 parent differs from the frozen Nav4 map")
        source_space = frozen["spatial_evidence"][parent]
        proof = verify_evidence(nav4.SOURCE_RUN,old_nodes[parent],source_plan,source_config,
                                None,full_episodes=True)
        require(proof["identity"]["space"]==frozen["spatial_source"] and
                proof["certificate_sha256"]==source_space["historical_certificate_sha256"],
                "parent spatial certificate changed")
        parents[parent] = source_space
        nodes.append({"id":parent,"arm":"parent","layout_hash":layout["layout_hash"]})
        for arm,(label,lane) in config["selection"].items():
            row,journal = select_candidate(source,parent,label,lane)
            identity = f"{parent}-{arm}"
            packet = (realize_legacy if lane=="A" else realize)(row["child_genome"])
            require(packet["package_hash"]==row["package_hash"] and
                    digest(packet["layout"])==digest(row["layout"]) and row["parent_layout_hash"]==layout["layout_hash"],
                    "phase 7.1 child failed deterministic package reconstruction")
            require(east_clearance_loop(packet["layout"]) is not None,"archived child lost physical east cycle")
            static_package(packet)
            publish(OUT/"packages"/f"{identity}.json",packet)
            nodes.append({"id":identity,"arm":arm,"parent":parent,"geometry_request":row["id"],"selection_journal":journal,
                          "layout_hash":packet["layout_hash"],"package_hash":packet["package_hash"],
                          "geometry":row["metrics"],"topology_changed":not nx.is_isomorphic(graph(layout),graph(packet["layout"])),
                          "generation_seconds":row["generation_seconds"]})
            matching = next((r for r in old_nodes.values() if r.get("layout_hash")==packet["layout_hash"]),None)
            if matching:
                proof = verify_evidence(nav4.SOURCE_RUN,matching,source_plan,source_config,None,full_episodes=True)
                require(proof["identity"]["space"]==frozen["spatial_source"], "matched layout space protocol changed")
                path = nav4.SOURCE_RUN/"space"/packet["layout_hash"]/"comparison.json"
                archive_space[identity] = {"path":path.relative_to(nav4.SOURCE_RUN).as_posix(),"sha256":sha(path),
                                          "certificate_sha256":proof["certificate_sha256"]}
            for pair in first:
                case = pair["case"]
                template = read(nav4.SOURCE_RUN/pair["historical"])
                fields = ("combat","layout_scale","case_id","ability","controls_version","telemetry","physics_hz")
                envelope = {k:template[k] for k in fields} | {"case":case,"package_hash":packet["package_hash"],
                                                              "layout_hash":packet["layout_hash"]}
                require(template["combat"]==source_config["combat"],"archived combat config changed")
                path = OUT/"inputs"/identity/f"{case['id']}.json"
                publish(path,envelope)
                pairs.append({"id":f"{identity}/{case['id']}","node":identity,"case":case,
                              "inputs_sha256":sha(path),"package_hash":packet["package_hash"]})
    require(len(nodes)==10 and len({n["layout_hash"] for n in nodes})==10 and len(pairs)==96,"unexpected trial size")
    require(10*(8-len(archive_space))<=config["depthmap_launch_cap"] and len(pairs)<=config["new_battle_cap"],
            "trial exceeds registered budget")
    protocol = {k:v for k,v in frozen.items() if k not in
                ("pairs","first_layout","initial_reuse","budget","spatial_evidence","cache_namespace_sha256")}
    protocol.update(scope=config["schema"],base_protocol_sha256=config["legacy_nav4_protocol_sha256"],
                    geometry_registration_sha256=sha(source/"registration.json"),compatibility_sha256=sha(MIXED/"compatibility.json"),
                    config_sha256=sha(CONFIG),depthmap_sha256=sha(DEPTHMAP),nodes=nodes,pairs=pairs,parent_space=parents,
                    reused_child_space=archive_space,expected_depthmap_launches=10*(8-len(archive_space)),
                    analysis={"normalization_divisor":100,"hv_reference":[0,0,0,0]},
                    budget={"new_battles":96,"reused_parent_battles":24,"depthmap_launches":config["depthmap_launch_cap"],
                            "godot_launches":config["godot_launch_cap"],"evolution":0,"training":0})
    protocol["cache_namespace_sha256"] = digest(protocol)
    publish(OUT/"evaluation_protocol.json",protocol)
    return protocol,frozen


@contextmanager
def depthmap_trace(protocol,stage,*,operation,log):
    ledger = OUT/"depthmap_attempts"
    number = len(list(ledger.glob("*.json")))+1
    require(stage=="depthmap" and number<=protocol["budget"]["depthmap_launches"],"Depthmap startup budget exhausted")
    path = ledger/f"{number:02d}.json"
    record = {"number":number,"operation":operation,"log":str(Path(log).relative_to(OUT))}
    publish(path,record)
    start = perf_counter()
    try:
        yield
    except BaseException:
        publish(ledger/f"{number:02d}.failed",record | {"seconds":perf_counter()-start})
        raise
    else:
        publish(ledger/f"{number:02d}.ok",record | {"seconds":perf_counter()-start,"log_sha256":sha(Path(log))})


def spatial(protocol,node,packet,execute):
    identity = node["id"]
    baseline = protocol["parent_space"][node["parent"]]
    reference = read(nav4.SOURCE_RUN/baseline["path"])
    require(sha(nav4.SOURCE_RUN/baseline["path"])==baseline["sha256"], "reference comparison changed")
    layout = packet["layout"]
    frozen = protocol["spatial_source"]
    output = OUT/"space"/identity
    path = output/"comparison.json"
    prior = protocol["reused_child_space"].get(identity)
    if prior:
        path = nav4.SOURCE_RUN/prior["path"]
        require(sha(path)==prior["sha256"],"reused child space evidence changed")
    else:
        result,sources = {},{}
        for state in STATES:
            state_dir = output/state
            if execute and not (state_dir/"complete.json").is_file():
                # The reference state profiles are already certified against the same graph and lattice.
                analyze_floor(shape(layout["floor"]),eye_obstacles(layout,state),state_dir,frozen["grid"],cli=DEPTHMAP,
                              trace=lambda stage,**args:depthmap_trace(protocol,stage,**args))
            complete = read(state_dir/"complete.json")
            require(complete["recipe"]["engine_sha256"]==protocol["depthmap_sha256"] and
                    complete["recipe"]["grid"]==frozen["grid"] and complete["recipe"]["radius"]=="n",
                    "space state receipt differs")
            from metrics import table
            table_path = state_dir/"metrics.csv"
            points = table(table_path)
            require(len(points)==complete["point_count"], "space sample count differs")
            converted=[dict(x_m=float(r["x"])/1000,z_m=float(r["y"])/1000,integration=float(r["Visual Integration [HH]"]),
                            connectivity=float(r["Connectivity"]),metric_m=float(r["Metric Mean Shortest-Path Distance"])/1000)
                       for r in points]
            result[state] = {"candidate":profile(converted,layout),"candidate_key":complete["key"],
                             "reference":reference[state]["reference"],"reference_key":reference[state]["reference_key"]}
            sources[state] = {n:sha(state_dir/n) for n in ("complete.json","metrics.csv","section.dxf")}
        result.update(state_distances({s:result[s]["candidate"] for s in STATES},{s:result[s]["reference"] for s in STATES}))
        result.update(layout_hash=node["layout_hash"],source_dxf_sha256=frozen["source_dxf"],
                      source_graph_sha256=frozen["source_graph"],grid_drawing_units=frozen["grid"])
        publish(path,result)
        publish(output/"certificate.json",{"states":sources,"comparison_sha256":sha(path),
                                           "reference_sha256":baseline["sha256"],"layout_hash":node["layout_hash"]})
    data = read(path)
    require(data["layout_hash"]==node["layout_hash"] and data["source_dxf_sha256"]==frozen["source_dxf"] and
            data["source_graph_sha256"]==frozen["source_graph"] and data["grid_drawing_units"]==frozen["grid"] and
            all(data[s]["reference_key"]==reference[s]["reference_key"] for s in STATES),
            "Spatial geometry or calibration identity differs")
    return path


def battle_spec(protocol,pair):
    path = OUT/"inputs"/pair["node"]/f"{pair['case']['id']}.json"
    require(sha(path)==pair["inputs_sha256"],"registered combat inputs changed")
    return {"mode":"auto","windows":[],"replay":str(path),"package":str(OUT/"packages"/f"{pair['node']}.json"),
            "implementation":protocol["navigation_implementation"],"policy_script":"res://"+nav4.nav4.POLICY,
            "cache_key":digest({"namespace":protocol["cache_namespace_sha256"],"case":pair["id"],
                                "inputs":pair["inputs_sha256"]})}


def certify_case(protocol,pair,path,spec):
    nav4.nav4.check_candidate_sources(path,nav4.ENGINE)
    envelope = read(Path(spec["replay"]))
    packet = read(Path(spec["package"]))
    raw = read(path)
    event = raw["events"][0]
    spawn = event["data"]
    layout = packet["layout"]
    layout_scale = envelope["layout_scale"]
    require(event["kind"]=="spawn" and event["step"]==0 and isclose(event["t"],0)
            and spawn["room_id"]==layout["spawn"]["room"] and spawn["boss_room_id"]==layout["boss"]["room"]
            and all(dist(spawn[key],[layout_scale*x for x in layout[role]["position"]])<1e-5
                    for key,role in (("player","spawn"),("boss","boss"))),
            "new result spawned outside its registered placement")
    require(digest({k:v for k,v in packet.items() if k!="package_hash"})==pair["package_hash"],
            "registered package hash changed")
    checked = nav4.check_case(protocol,pair,path,spec["cache_key"],
                              reference=envelope | {"events":[event]},packet=packet)
    publish(path.parent/"case_evidence.json",checked)
    return path,checked


def collect_battles(protocol):
    pairs = {p["id"]:p for p in protocol["pairs"]}
    results = {}
    receipts = sorted(OUT.glob("attempts/*/launch.json"),key=lambda p:int(p.parent.name))
    for i,path in enumerate(receipts,1):
        receipt = read(path)
        key = receipt["kind"]
        pair = pairs[key]
        request = path.parent/"request.json"
        result = path.parent/"result.json"
        spec = battle_spec(protocol,pair)
        require(receipt["number"]==i and receipt["godot_sha256"]==protocol["godot_sha256"]
                and receipt["request_sha256"]==sha(request) and read(request)==spec | {"output":str(result)},
                "Nav4 launch receipt changed")
        if not result.is_file():
            continue
        require(key not in results and read(path.parent/"exit.json")["returncode"]==0,
                "duplicate or uncertified new battle")
        results[key] = certify_case(protocol,pair,result,spec)
    return results


def new_score(protocol,node,packet,space_path,pairs,results):
    raw = [read(results[p["id"]][0]) | {"case":p["case"]} for p in pairs]
    recipe = {"backend":protocol["backend"],"layout_scale":protocol["case_parameters"]["layout_scale"],
              "layout_hash":node["layout_hash"],"package_hash":node["package_hash"],"combat":raw[0]["combat"],
              "cases":{p["case"]["id"]:results[p["id"]][1]["sha256"] for p in pairs}}
    key = sha(OUT/"evaluation_protocol.json")
    score = scoring.calculate(packet,space_path,raw,recipe,key)
    del score["nav3_protocol_sha256"]
    score.update(nav4_protocol_sha256=key,episode_sha256=recipe["cases"])
    minimum = protocol["case_parameters"]["minimum_winning_routes"]
    summary = scoring.score_view(score,raw,minimum)
    if summary["wins"]<minimum:
        summary["axes"] = summary["axes"] | {"D":None}
        summary["complete_axes"] = False
    base = OUT/"scoring"/node["id"]
    publish(base/"score.json",score)
    publish(base/"summary.json",summary)
    return summary,score


def compare(protocol,results,summaries,gates):
    rows = [node_result(n,results,summaries,gates) for n in protocol["nodes"]]
    groups = {}
    for parent in protocol["parent_space"]:
        family = [r for r in rows if r["id"]==parent or r.get("parent")==parent]
        base = family[0]
        for row in family[1:]:
            comparable = row["research_comparable"] and base["research_comparable"]
            row["marginal_hv"] = reward([base],row) if comparable else None
            row["signed_hv_replacement"] = volume([row])-volume([base]) if comparable else None
            row["dominated_by"] = [r["id"] for r in family if row["research_comparable"]
                                   and r["research_comparable"] and dominates(r,row)]
            row["dominates"] = [r["id"] for r in family if row["research_comparable"]
                                and r["research_comparable"] and dominates(row,r)]
            row["deltas"] = {axis:row["scores"][axis]-base["scores"][axis] if row["scores"][axis] is not None
                             and base["scores"][axis] is not None else None for axis in AXES}
            row["delta_Q"] = row["Q"]-base["Q"] if comparable else None
        ready = [r for r in family if r["research_comparable"]]
        groups[parent] = {"full_front":[r["id"] for r in ready if not any(dominates(other,r) for other in ready)],
                          "parent_plus_local_hv":volume(family[:2]),"combined_hv":volume(ready),
                          "research_comparable_children":sum(r["research_comparable"] for r in family[1:])}
    return rows,groups


def run(mode,godot):
    config = read(CONFIG)
    with writer_lock(OUT):
        protocol,frozen = register(config)
        if mode=="register":
            return
        parents = tuple(protocol["parent_space"])
        old_results,summaries = reuse_root_tree(frozen,parents)
        if mode=="run":
            require(sha(godot)==protocol["godot_sha256"],"wrong Godot binary")
        results = collect_battles(protocol)
        gates,timing = {},{}
        for node in protocol["nodes"]:
            if node["id"] in parents:
                continue
            identity = node["id"]
            packet = read(OUT/"packages"/f"{identity}.json")
            space_path = spatial(protocol,node,packet,mode=="run")
            pairs = [p for p in protocol["pairs"] if p["node"]==identity]
            for pair in pairs:
                if mode=="run" and pair["id"] not in results:
                    spec = battle_spec(protocol,pair)
                    start = perf_counter()
                    path = nav4.nav4.launch(godot,nav4.nav4.RUNNER,spec,pair["id"],nav4.ENGINE,
                                            output=OUT,start_cap=protocol["budget"]["godot_launches"])
                    publish(path.parent/"timing.json",{"seconds":perf_counter()-start})
                    results[pair["id"]] = certify_case(protocol,pair,path,spec)
                require(pair["id"] in results,"registered battle missing:"+pair["id"])
            gate = nav4.layout_gate(identity,pairs,results)
            gates[identity] = gate
            publish(OUT/"scoring"/identity/"mechanism_gate.json",gate)
            if gate["passed"]:
                summaries[identity] = new_score(protocol,node,packet,space_path,pairs,results)
            timing[identity] = {
                "battle_seconds":sum(read(results[p["id"]][0].parent/"timing.json")["seconds"] for p in pairs),
                "depthmap_seconds":sum(read(receipt)["seconds"] for receipt in sorted((OUT/"depthmap_attempts").glob("*.ok"))
                                       if read(receipt)["log"].startswith(f"space\\{identity}\\") or
                                          read(receipt)["log"].startswith(f"space/{identity}/")),
                "space_sha256":sha(space_path)}
            print(f"{identity}: Nav4 mechanism passed={gate['passed']}, space evidence registered",flush=True)
        depthmap_count = len(list(OUT.glob("depthmap_attempts/*.json")))
        require(len(results)==96 and len(old_results)==24 and len(old_results | results)==120
                and depthmap_count==protocol["expected_depthmap_launches"],"incomplete budget ledger")
        rows,groups = compare(protocol,old_results | results,summaries,gates)
        publish(OUT/"comparison.json",{"schema":config["schema"],"protocol_sha256":sha(OUT/"evaluation_protocol.json"),
                                        "nodes":rows,"groups":groups,"timing":timing,"new_battles":len(results),
                                        "reused_battles":len(old_results),"depthmap_launches":depthmap_count,
                                        "godot_launches":len(list(OUT.glob("attempts/*/launch.json")))})
        print("Nav4 trial complete: 96 new battles, 24 reused",flush=True)


if __name__=="__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("mode",choices=("register","run","verify"))
    parser.add_argument("--godot",type=Path,default=Path(read(ROOT/"configs/phase6_edits_v1.json")["godot"]))
    args = parser.parse_args()
    run(args.mode,args.godot)
