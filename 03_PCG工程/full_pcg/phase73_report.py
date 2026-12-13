"""Independent Pareto / box union audit. Read archived slots only; never evaluate."""
from collections import Counter
from itertools import combinations
from math import isclose
from statistics import mean, median
from functools import lru_cache
import argparse
import gzip
import json
import networkx as nx
from datetime import datetime, timezone
from .common import read, write, digest
from .coarse_audit import measure
from .phase73_run import OUT
from .phase73_integrity import budget
from .multiscale_audit import sha
from .shell_genome import graph
from .shell_genome_v2 import realize
from .shell_pilot import eligible, select
from learning_pcg.bandit.policy import volume

from .phase73_bundle import AXES, independent


def distribution(values):
    v = sorted(values)
    return dict(min=min(v),max=max(v),median=median(v),mean=mean(v),values=v) if v else None


@lru_cache(None)
def costs(key, root=OUT):
    folder = root/'layouts'/key
    cert = folder/'result_certificate.json'
    protocol = read(folder/'evaluation_protocol.json')
    trials = sorted(folder.glob('attempts/*/launch.json'))
    space = list(folder.glob('depthmap_attempts/*.json'))
    times = [read(p.parent/'timing.json')['seconds'] for p in trials if (p.parent/'timing.json').exists()]
    timings = [sum(read(folder/'space'/key/state/'complete.json')['timing_seconds'].values())
               for state in ('initial','all_open')]
    battles = {}
    for launch in trials:
        if not (launch.parent/'result.json').exists():
            continue
        info = read(launch.parent/'case_evidence.json')
        case = info['case'].split('/')[-1]
        battles[case] = info['metrics']['result']
        if read(cert)['files'][f'attempts/{launch.parent.name}/result.json'] != info['sha256']:
            raise ValueError('battle differs from receipt '+key)
    if len(battles)!=12 or len(protocol['pairs'])!=12:
        raise ValueError('incomplete evidence '+key)
    return dict(godot=len(trials), depthmap=len(space), godot_s=sum(times), depthmap_s=sum(timings),
                unmeasured_launches=len(trials)-len(times), certificate=sha(cert), battles=battles)


def analysis(partial=False):
    spec = read(OUT/'registration.json')
    groups, layouts, graphs, owners = {}, {}, [], {}
    @lru_cache(None)
    def difference(before, after):
        result = measure(layouts[before],layouts[after])
        # Sum of polygon areas traverses a set of room IDs in the legacy helper.
        result['partition_xor_m2'] = round(result['partition_xor_m2'], 9)
        return result

    def diversity(rows):
        keys = sorted({r['layout_hash'] for r in rows if r.get('layout_hash')})
        pairs = [difference(a,b)['aligned_xor'] for a,b in combinations(keys,2)]
        return dict(layouts=len(keys),mean_aligned_xor=mean(pairs) if pairs else None,
                    topologies=len({r['topology'] for r in rows if 'topology' in r}),
                    rooms=dict(Counter(r['rooms'] for r in rows if 'rooms' in r)),
                    cycles=dict(Counter(r['cycles'] for r in rows if 'cycles' in r)),
                    orientations=dict(Counter(r['orientation'] for r in rows if 'orientation' in r)),
                    aspect=distribution(r['aspect'] for r in rows if 'aspect' in r))

    for arm in 'ABC':
        nodes, timeline, receipts = {}, [], {}
        for gen in range(4):
            path = OUT/arm/f'generation_{gen:02}.json'
            if not path.exists():
                if partial:
                    break
                raise ValueError(f'missing {path}')
            batch = read(path)
            receipts[path.name] = sha(path)
            if len(batch['requests'])!=8 or batch['synthetic'] or batch['generation']!=gen:
                raise ValueError(f'unexpected generation {path}')
            before_live = [nodes[k] for k in timeline[-1]['survivors']] if gen else []
            new = []
            for j,r in enumerate(batch['requests']):
                key,identity = r.get('layout_hash'), r['id']
                if gen:
                    slot = OUT/arm/'requests'/f'{gen:02}-{j:02}.json'
                    if read(slot)!=r or r['detail']['planned_scale']!=spec['schedule'][arm][gen-1][j]:
                        raise ValueError('slot differs '+identity)
                elif key != spec['initial'][j]:
                    raise ValueError('initial mismatch')
                parent = nodes[r['parents'][0]] if gen else None
                if gen and (parent['gen'] >= gen or parent['layout_hash']!=r['parent_layout_hash'] or
                            not eligible(parent) or len(r['parents'])!=1):
                    raise ValueError('bad lineage')
                if gen and (identity != f'{arm}-{gen}-{j:02}' or
                            not 0 <= r['detail']['attempts'] <= spec['config']['attempt_limit']):
                    raise ValueError('slot identity or attempt budget differs')
                if identity in nodes:
                    raise ValueError('duplicate slot id')
                row = {k:v for k,v in r.items() if k!='genome'}
                row.update(gen=gen, eligible=eligible(r), scale=r.get('detail',{}).get('planned_scale','initial'),
                           operator=r.get('detail',{}).get('actual_operator') if gen else 'initial',
                           chain=(parent['chain'] if parent else [])+[identity])
                if key:
                    if key not in layouts:
                        packet = realize(r['genome'])
                        if packet['layout_hash']!=key or packet['package_hash']!=r['package_hash']:
                            raise ValueError('cannot rebuild '+identity)
                        layouts[key] = packet['layout']
                    layout = layouts[key]
                    g = graph(layout)
                    group = next((i for i,h in enumerate(graphs) if nx.is_isomorphic(h,g)),len(graphs))
                    if group==len(graphs):
                        graphs.append(g)
                    pivot = r['genome']['macro']['initial_draw']['pivot_y']
                    def side(names):
                        polys = [room for room in layout['rooms'] if room['id'].startswith(names)]
                        moment=sum((room['center'][1]-pivot)*room['area'] for room in polys)
                        return '+' if moment>0 else '-'
                    row.update(topology=group,rooms=len(g),cycles=layout['topology']['cycles'],
                               orientation=side(('left','north','south'))+side('east'),
                               aspect=layout['metrics']['aspect'], genome_hash=digest(r['genome']))
                    if gen:
                        owner = owners.setdefault(key,identity)
                        row.update(cost=costs(key),cached=owner!=identity,first_evaluation=owner,
                                   geometry=difference(parent['layout_hash'],key))
                        if eligible(r):
                            row['delta'] = {k:r['scores'][k]-parent['scores'][k] for k in AXES}
                            row['delta']['Q'] = r['Q']-parent['Q']
                            row['parent_hv_delta'] = volume([r])-volume([parent])
                            row['marginal_hv'] = volume([*nodes.values(),r])-volume(nodes.values())
                nodes[identity] = row
                new.append(row)
            live = [nodes[k] for k in batch['survivors']]
            if gen and [r['id'] for r in select(before_live+new,8)] != batch['survivors']:
                raise ValueError('selection differs')
            current = independent(live)[0]
            front,hv = independent(nodes.values())
            if (current != sorted(batch['current_pareto']) or
                front != sorted(batch.get('cumulative_pareto',current)) or
                not isclose(hv,volume(list(nodes.values())),abs_tol=1e-11,rel_tol=0)):
                raise ValueError('independent frontier or HV differs '+str(path))
            timeline.append(dict(generation=gen,cumulative_hv=hv,delta=hv-timeline[-1]['cumulative_hv'] if gen else 0,
                                 survivors=batch['survivors'],current=current,front=front,
                                 valid=sum(bool(r.get('layout_hash')) for r in new),
                                 complete=sum(r['eligible'] for r in new),
                                 generation_diversity=diversity(new),pareto_diversity=diversity([nodes[i] for i in front]),
                                 live_diversity=diversity(live)))
        if not timeline:
            continue
        all_valid = [r for r in nodes.values() if r['eligible']]
        children = [r for r in nodes.values() if r['gen']]
        evaluated = [r for r in children if 'cost' in r]
        fresh = [r for r in evaluated if not r['cached']]
        delta = timeline[-1]['cumulative_hv'] - timeline[0]['cumulative_hv']
        def byaxis(row,axis):
            return row['Q'] if axis=='Q' else row['scores'][axis]
        def totals(records):
            return {k:sum(r['cost'][k] for r in records) for k in
                    ['depthmap','godot','godot_s','depthmap_s','unmeasured_launches']}
        actual, logical = totals(fresh), totals(evaluated)
        geom = [r['geometry_seconds'] for r in children if 'geometry_seconds' in r]
        time = sum(geom)+logical['godot_s']+logical['depthmap_s']
        ops = {}
        for r in children:
            op = r['operator'] or 'unavailable'
            bucket = ops.setdefault(op,dict(count=0,valid=0,complete=0,hv=0.,final=0))
            bucket['count']+=1
            bucket['valid']+=bool(r.get('layout_hash'))
            bucket['complete']+=r['eligible']
            bucket['hv']+=r.get('marginal_hv',0.)
            bucket['final']+=r['id'] in timeline[-1]['front']
        if not isclose(sum(v['hv'] for v in ops.values()),delta,abs_tol=1e-10):
            raise ValueError('attribution mismatch')
        stamps = [(OUT/arm/f"generation_{r['generation']:02}.json").stat().st_mtime for r in timeline]
        wall = stamps[-1]-stamps[0]
        candidates = [r for r in children if r['eligible']]
        groups[arm] = dict(generations=timeline, nodes=nodes, receipts=receipts, net_hv=delta,
                          file_times_utc=[datetime.fromtimestamp(t,timezone.utc).isoformat() for t in stamps],
                          elapsed_including_halts_s=wall,
                          hv_per_wall_s=delta/wall if wall else None,
                          hv_per_nominal_engine_s=delta/(logical['godot_s']+logical['depthmap_s']) if evaluated else None,
                          engine_s_per_complete=(logical['godot_s']+logical['depthmap_s'])/len(candidates) if candidates else None,
                          scheduled_scales=dict(Counter(r['scale'] for r in children)),
                          actual_scales=dict(Counter(r['scale'] for r in children if r['operator'])),
                          evaluated_scales=dict(Counter(r['scale'] for r in evaluated)),
                          complete_scales=dict(Counter(r['scale'] for r in candidates)),
                          planned_operators=dict(Counter(r['detail']['planned_operator'] for r in children)),
                          replacements=dict(Counter(r['detail']['replacement_reason'] for r in children if r['detail']['replacement_reason'])),
                          eligible_child_diversity=diversity(candidates),
                          failure_reasons=dict(Counter(reason for r in children if not r['eligible'] for reason in
                              [r['detail'].get('issue') or r['status']])),
                          offspring_distribution={k:distribution(byaxis(r,k) for r in candidates) for k in AXES+'Q'},
                          valid=len(evaluated),fresh=len(fresh),complete=sum(r['eligible'] for r in children),
                          geometry_s=sum(geom), geometry_unknown=len(children)-len(geom), logical=logical,actual=actual,
                          hv_per_request=delta/len(children) if children else None,
                          hv_per_layout=delta/len(evaluated) if evaluated else None,
                          hv_per_measured_s=delta/time if time else None,
                          diversity=diversity(all_valid),operators=ops,
                          status=dict(Counter(r['status'] for r in children)),
                          geometry_status=dict(Counter(r['detail']['status'] for r in children)),
                          distribution={k:distribution(byaxis(r,k) for r in all_valid) for k in AXES+'Q'},
                          best={k:max(all_valid,key=lambda r:byaxis(r,k))['id'] for k in AXES+'Q'})
    result = dict(schema='phase73-box-audit/1',registration=sha(OUT/'registration.json'),
                  config=spec['config'],schedule=spec['schedule'], normalization=100,hv_reference=[0]*4,groups=groups,
                  full=not partial)
    if not partial:
        ledger = budget(OUT,spec['config'])
        if ledger['layouts']!=len(owners) or any(
                ledger[k]!=sum(g['actual'][k] for g in groups.values()) for k in ('depthmap','godot')):
            raise ValueError('unattributed cost')
        for arm,group in groups.items():
            verified = read(OUT/f'verified_{arm}.json')
            expected = {key:r for key,r in group['nodes'].items() if 'cost' in r}
            if set(verified)!=set(expected) or any(
                    proof['certificate']!=expected[key]['cost']['certificate'] or
                    proof['status']!=expected[key]['status'] or proof['episodes']!=12
                    for key,proof in verified.items()):
                raise ValueError('missing verified layout(s) '+arm)
        result['ledger'] = ledger
        result['diagnostic_starts']=len(list(OUT.glob('diagnosis/attempts/*/launch.json')))
        if result['diagnostic_starts']>6 or sum(sum(g['status'].values()) for g in groups.values()) != spec['config']['max_new_offspring_requests']:
            raise ValueError('diagnostic or request budget mismatch')
        result['elapsed_including_halts_s']=((OUT/'C/generation_03.json').stat().st_mtime-
                                            (OUT/'A/generation_00.json').stat().st_mtime)
        plans = gzip.compress(json.dumps(layouts,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode(),mtime=0)
        bundle = OUT/'plans.json.gz'
        if not bundle.exists():
            bundle.write_bytes(plans)
        if gzip.decompress(bundle.read_bytes())!=gzip.decompress(plans):
            raise ValueError('plan archive changed')
        result['plans_sha256']=sha(bundle)
        generations = {arm:[read(OUT/arm/f'generation_{i:02}.json') for i in range(4)] for arm in groups}
        data = gzip.compress(json.dumps(generations,ensure_ascii=False,separators=(',',':')).encode(),mtime=0)
        archive = OUT/'generations.json.gz'
        if not archive.exists():
            archive.write_bytes(data)
        if digest(json.loads(gzip.decompress(archive.read_bytes()))) != digest(generations):
            raise ValueError('generation bundle differs')
        result['generations_sha256']=sha(archive)
        if (OUT/'summary.json').exists() and digest(read(OUT/'summary.json')) != digest(result):
            raise ValueError('published summary differs')
        if not (OUT/'summary.json').exists():
            write(OUT/'summary.json',result)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--partial',action='store_true',help='only inspect committed generations, no publication')
    for name,g in analysis(parser.parse_args().partial)['groups'].items():
        print(name, g['status'], [r['cumulative_hv'] for r in g['generations']],g['best'],g['actual'])

