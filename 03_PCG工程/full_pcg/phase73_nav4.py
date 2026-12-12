"""Isolated Nav4 evaluator adapter for Phase 7.3.

Each layout gets a separate directory. The caller must preregister the global
budget and serialize evaluations; no historical evidence is modified.
"""
from pathlib import Path
from time import perf_counter

from combat_pcg.contracts import require
from full_pcg.common import ROOT, digest, read, write
from full_pcg.multiscale_audit import sha
from .phase73_integrity import certified
from learning_pcg.pcgrl.v2 import multiscale_nav4 as backend


class Nav4Evaluator:
    def __init__(self, output, godot, frozen, source_protocol, depthmap_cap=800, battle_cap=960):
        self.output = Path(output).resolve()
        self.godot = Path(godot).resolve()
        self.frozen = frozen
        self.source = source_protocol
        self.depthmap_cap = depthmap_cap
        self.battle_cap = battle_cap
        require(sha(self.godot) == frozen["godot_sha256"], "Godot binary changed")
        require(sha(backend.DEPTHMAP) == source_protocol["depthmap_sha256"], "Depthmap binary changed")

    def evaluate(self, packet, *, cache_only=False):
        key = packet["layout_hash"]
        target = self.output / "layouts" / key
        require(target.exists() or len(list((self.output/"layouts").glob("*"))) < 72, "layout budget exhausted")
        require(not cache_only or (target/"result_certificate.json").is_file(), "committed certificate missing")
        target.mkdir(parents=True, exist_ok=True)
        protocol_path = target / "evaluation_protocol.json"
        package_path = target / "packages" / f"{key}.json"
        source_root = "root-01.1"
        pairs = []
        for original in [p for p in self.frozen["pairs"] if p["node"] == source_root]:
            template = read(backend.nav4.SOURCE_RUN / original["historical"])
            fields = ("combat", "layout_scale", "case_id", "ability", "controls_version", "telemetry", "physics_hz")
            envelope = {k: template[k] for k in fields} | {
                "case": original["case"], "package_hash": packet["package_hash"], "layout_hash": key}
            input_path = target / "inputs" / key / (original["case"]["id"] + ".json")
            if input_path.exists() or cache_only or protocol_path.exists():
                require(read(input_path) == envelope, "combat input changed")
            else:
                write(input_path, envelope)
            pairs.append({"id": key + "/" + original["case"]["id"], "node": key,
                          "case": original["case"], "inputs_sha256": sha(input_path),
                          "package_hash": packet["package_hash"]})
        require(len(pairs) == 12, "incomplete case definitions")
        protocol = {k: v for k, v in self.source.items() if k not in
                    ("pairs", "nodes", "budget", "cache_namespace_sha256", "reused_child_space")}
        protocol.update(scope="phase73-nav4/1", nodes=[{"id": key, "layout_hash": key,
                        "package_hash": packet["package_hash"], "parent": source_root}],
                        pairs=pairs, reused_child_space={}, budget={"depthmap_launches": 10})
        protocol["cache_namespace_sha256"] = digest(protocol)
        if protocol_path.exists() or cache_only or (target/"result_certificate.json").exists():
            require(digest(read(protocol_path)) == digest(protocol) and
                    digest(read(package_path)) == digest(packet), "cached protocol changed")
        else:
            write(package_path, packet)
            write(protocol_path, protocol)
        if (target / "result_certificate.json").exists():
            return certified(target, protocol)
        # The reused module is scoped to this isolated process and restored even
        # if an external executable fails.
        previous = backend.OUT
        backend.OUT = target
        try:
            used_depthmap = len(list(self.output.glob("layouts/*/depthmap_attempts/*.json")))
            used_battles = len(list(self.output.glob("layouts/*/attempts/*/launch.json")))
            local_depthmap = len(list(target.glob("depthmap_attempts/*.json")))
            require(used_depthmap + max(0, 10 - local_depthmap) <= self.depthmap_cap,
                    "Depthmap budget exhausted")
            node = protocol["nodes"][0]
            space = backend.spatial(protocol, node, packet, True)
            results = backend.collect_battles(protocol)
            for pair in pairs:
                if pair["id"] in results:
                    continue
                used_battles = len(list(self.output.glob("layouts/*/attempts/*/launch.json")))
                require(used_battles < self.battle_cap, "Godot budget exhausted")
                spec = backend.battle_spec(protocol, pair)
                start = perf_counter()
                path = backend.nav4.nav4.launch(
                    self.godot, backend.nav4.nav4.RUNNER, spec, pair["id"], backend.nav4.ENGINE,
                    output=target, start_cap=24)
                write(path.parent / "timing.json", {"seconds": perf_counter() - start})
                results[pair["id"]] = backend.certify_case(protocol, pair, path, spec)
            gate = backend.nav4.layout_gate(key, pairs, results)
            if not gate["passed"]:
                result = {"status": "ERROR", "mechanism_gate": gate, "scores": None}
            else:
                summary, _ = backend.new_score(protocol, node, packet, space, pairs, results)
                result = {"status": "COMPLETE_DRAFT" if summary["rank_eligible"] and
                          summary["complete_axes"] else "UNCERTAIN", "scores": summary["axes"],
                          "Q": summary["Q"], "mechanism_gate": gate}
            write(target / "result.json", result)
            artifacts = [package_path, space, target / "result.json",
                         target / "space" / key / "certificate.json"]
            artifacts += [target / "space" / key / state / name
                          for state in ("initial", "all_open")
                          for name in ("complete.json", "metrics.csv", "section.dxf")]
            artifacts += [results[pair["id"]][0] for pair in pairs]
            if gate["passed"]:
                artifacts += [target / "scoring" / key / name for name in ("score.json", "summary.json")]
            write(target / "result_certificate.json", {"protocol_sha256": sha(protocol_path),
                  "files": {p.relative_to(target).as_posix(): sha(p) for p in artifacts}})
            return result
        finally:
            backend.OUT = previous
