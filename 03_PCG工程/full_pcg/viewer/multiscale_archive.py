"""Read the Phase 7 archives without running the evaluator or the generator."""

import csv
from gzip import decompress
from hashlib import file_digest, sha256
import json

from full_pcg.common import ROOT, read
from full_pcg.viewer.depthmap import read_depthmap_grid


OUTPUT = ROOT.parent / "04_PCG实验输出"
OPERATORS = {
    "legacy_local": "原有局部变异", "wing_resize": "Wing Resize · 翼部伸缩",
    "envelope_reshape": "Envelope Reshape · 外轮廓重塑", "region_repartition": "Region Repartition · 区域重划分",
}
ARMS = dict(zip("ABCD", OPERATORS.values(), strict=True))
LOCAL = {
    "local": "局部编辑", "merge": "合并房间", "split": "拆分房间",
    "move_partition": "移动隔墙", "shift_opening": "移动门洞",
    "seal_connection": "封闭连接", "restore_connection": "恢复连接",
}
STATUS = {"valid": "合法", "invalid": "无效", "rejected": "拒绝", "blocked_dependency": "前步失败，未执行"}


def file_hash(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


class MultiscaleArchive:
    def __init__(self, output=OUTPUT):
        self.geometry = output / "geometry/phase71_multiscale_geometry_v1"
        self.mixed = output / "geometry/phase72_mixed_shell_v1"
        self.trial = output / "geometry/phase72_multiscale_nav4_v1"
        self.history = output / "learning/phase68_nav4_evaluation_v1"
        self.baseline = output / "learning/phase68_edit_tree_v1"

    def catalog(self):
        with (self.geometry / "requests.csv").open(encoding="utf-8-sig", newline="") as stream:
            return list(csv.DictReader(stream))

    def parent(self, identity):
        return read(self.geometry / "parents" / f"{identity}.json")["layout"]

    def request(self, row):
        path = self.geometry / "requests" / f"{row['id']}.json"
        if not path.is_file():
            return None
        result = read(path)
        if result["id"] != row["id"] or result.get("package_hash", "") != row["package_hash"]:
            raise ValueError(f"请求与布局登记不一致 {row['id']}")
        return result

    def chains(self):
        path = self.mixed / "compatibility.json"
        source = path.read_bytes()
        data = json.loads(source)
        cache = self.mixed / "viewer_layouts.json.gz"
        material = json.loads(decompress(cache.read_bytes()))
        if sha256(source).hexdigest() != material["source_sha256"]:
            raise ValueError("混合谱系平面与原归档不一致")
        layouts = material["layouts"]
        chains = {}
        for row in data["rows"]:
            if not row["chain"].startswith("chain"):
                continue
            if row["status"] == "valid" and layouts[row["id"]]["layout_hash"] != row["layout_hash"]:
                raise ValueError(f"混合节点布局身份不一致 {row['id']}")
            chains.setdefault((row["root"], row["chain"]), []).append(row)
        roots = {root: self.parent(root) for root, _ in chains}
        return chains, layouts, roots

    def comparison(self):
        path = self.trial / "evaluation_protocol.json"
        results = read(self.trial / "comparison.json")
        if file_hash(path) != results["protocol_sha256"]:
            raise ValueError("评分与冻结协议不一致")
        return results, read(path)

    def trial_layout(self, node):
        if node["arm"] == "parent":
            layout = self.parent(node["id"])
        else:
            packet = read(self.trial / "packages" / f"{node['id']}.json")
            if packet["package_hash"] != node["package_hash"]:
                raise ValueError(f"评分布局包不一致 {node['id']}")
            layout = packet["layout"]
        if layout["layout_hash"] != node["layout_hash"]:
            raise ValueError(f"评分布局与归档不一致 {node['id']}")
        return layout

    def battle_index(self):
        index = {}
        for root in (self.history, self.trial):
            for receipt in (root / "attempts").glob("*/case_evidence.json"):
                evidence = read(receipt)
                index[evidence["case"]] = (receipt.with_name("result.json"), receipt, evidence["sha256"], "metrics")
        reuse = read(self.history / "evaluation_protocol.json")["initial_reuse"]
        if reuse["eligible"]:
            folder = self.history.with_name("phase68_path_stability_v1")
            receipt = folder / "full_check.json"
            evidence = read(receipt)
            if not evidence["passed"] or evidence["nav4_sha256"] != reuse["sha256"]:
                raise ValueError("复用的 Nav4 对局与证书不一致")
            path = folder / "attempts" / f"{evidence['attempt']:02d}" / "result.json"
            index[reuse["case"]] = (path, receipt, reuse["sha256"], "result")
        return index

    def space(self, protocol, node, state):
        identity = node["id"]
        reference = protocol["parent_space"].get(identity) or protocol["reused_child_space"].get(identity)
        if reference:
            path = self.baseline / reference["path"]
            if file_hash(path) != reference["sha256"]:
                raise ValueError("空间点网格证书不一致")
            return read_depthmap_grid(self.baseline, node["layout_hash"], state, read(path))
        folder = self.trial / "space" / identity
        certificate = read(folder / "certificate.json")
        path = folder / "comparison.json"
        if file_hash(path) != certificate["comparison_sha256"] or certificate["layout_hash"] != node["layout_hash"]:
            raise ValueError("空间评价证书与布局不一致")
        for name in ("complete.json", "metrics.csv"):
            if file_hash(folder / state / name) != certificate["states"][state][name]:
                raise ValueError("空间点网格与证书不一致")
        return read_depthmap_grid(self.trial, node["layout_hash"], state, read(path), directory=folder / state)


def read_battle(path, receipt, expected, metrics_key, layout_hash):
    if file_hash(path) != expected:
        raise ValueError("战斗回放文件与证据哈希不一致")
    raw = read(path)
    if raw["layout_hash"] != layout_hash or raw["schema"] != "combat-batch/godot-nav4":
        raise ValueError("回放场景或 Nav4 协议不一致")
    return {key: raw[key] for key in ("frames", "events", "duration_s", "physics_hz", "result", "phase")}, read(receipt)[metrics_key]
