"""Offline check of portable archives using only the standard library."""
from hashlib import sha256
from math import isfinite, isclose
import gzip
import json

from .common import ROOT, digest, read

AXES = 'SFPD'


def union(points):
    """Sweep dimension by dimension, maximizing positive boxes from zero."""
    if not points:
        return 0.
    if len(points[0]) == 1:
        return max(x[0] for x in points)
    total = prior = 0.
    for edge in sorted({x[0] for x in points}):
        total += (edge-prior)*union([x[1:] for x in points if x[0] >= edge])
        prior = edge
    return total


def independent(rows):
    points = {}
    for r in rows:
        if r['status'] != 'COMPLETE_DRAFT':
            continue
        scores = tuple(r['scores'][k]/100 for k in AXES)
        if not all(isfinite(v) and 0 <= v <= 1 for v in scores):
            raise ValueError('bad score')
        points[r['id']] = scores
    front = {k:x for k,x in points.items() if not any(
        y != x and all(a>=b for a,b in zip(y,x)) for y in points.values())}
    return sorted(front), union(list(front.values()))


def check(path=ROOT.parent/'04_PCG实验输出/runs/phase73_coarse_v1'):
    summary = read(path/'summary.json')
    def unpack(name):
        data = (path/(name+'.json.gz')).read_bytes()
        if sha256(data).hexdigest() != summary[name+'_sha256']:
            raise ValueError('bundle hash differs: '+name)
        return json.loads(gzip.decompress(data))

    source = path/'registration.json'
    spec = read(source)
    if (not summary['full'] or summary['registration'] != sha256(source.read_bytes()).hexdigest()
            or summary['config'] != spec['config'] or summary['schedule'] != spec['schedule']
            or summary['hv_reference'] != [0]*4 or summary['normalization'] != 100):
        raise ValueError('not the registered comparison')
    plans, generations = unpack('plans'), unpack('generations')
    for key,layout in plans.items():
        if digest({k:v for k,v in layout.items() if k!='layout_hash'}) != key:
            raise ValueError('layout content differs '+key)
    seen, costs = set(), dict(depthmap=0,godot=0)
    for arm in 'ABC':
        data = summary['groups'][arm]
        proofs = read(path/f'verified_{arm}.json')
        archive = {}
        if len(generations[arm])!=4 or len(data['generations'])!=4:
            raise ValueError('incomplete generations')
        for gen,batch in enumerate(generations[arm]):
            row = data['generations'][gen]
            if (batch['generation']!=gen or len(batch['requests'])!=8 or batch['synthetic']
                    or batch['survivors']!=row['survivors'] or row['generation']!=gen):
                raise ValueError('generation differs')
            for j,r in enumerate(batch['requests']):
                identity = r['id']
                shown = data['nodes'][identity]
                if identity in archive or any(r[k]!=shown[k] for k in r if k!='genome'):
                    raise ValueError('slot differs '+identity)
                key = r['layout_hash']
                if gen:
                    parent, = r['parents']
                    if (archive[parent]['status']!='COMPLETE_DRAFT' or data['nodes'][parent]['gen']>=gen
                            or archive[parent]['layout_hash']!=r['parent_layout_hash']
                            or shown['chain']!=data['nodes'][parent]['chain']+[identity]
                            or shown['scale']!=spec['schedule'][arm][gen-1][j]):
                        raise ValueError('lineage differs '+identity)
                elif key!=spec['initial'][j] or r['parents']:
                    raise ValueError('different G0')
                if key:
                    if plans[key]['layout_hash']!=key or digest(r['genome'])!=shown['genome_hash']:
                        raise ValueError('missing geometry '+identity)
                    if gen:
                        proof = proofs.pop(identity)
                        if (proof['certificate']!=shown['cost']['certificate'] or proof['episodes']!=12
                                or proof['status']!=r['status'] or (key in seen)!=shown['cached']):
                            raise ValueError('certificate differs '+identity)
                        if key not in seen:
                            for metric in costs:
                                costs[metric] += shown['cost'][metric]
                        seen.add(key)
                archive[identity]=r
            front,hv = independent(archive.values())
            current = independent([archive[k] for k in batch['survivors']])[0]
            if (front!=row['front'] or current!=row['current'] or current!=sorted(batch['current_pareto'])
                    or front!=sorted(batch.get('cumulative_pareto',current))
                    or not isclose(hv,row['cumulative_hv'],abs_tol=1e-11,rel_tol=0)):
                raise ValueError(f'{arm} G{gen} Pareto/HV mismatch')
        if proofs or set(archive)!=set(data['nodes']):
            raise ValueError('unexpected slots')
    if costs | {'layouts':len(seen)} != summary['ledger'] or seen | set(spec['initial'])!=set(plans):
        raise ValueError('budget or layout mismatch')
    return summary, plans


if __name__ == '__main__':
    summary, plans = check()
    print(len(plans),'plans verified',summary['ledger'])
    for arm,group in summary['groups'].items():
        print(arm,[round(row['cumulative_hv'],9) for row in group['generations']])
