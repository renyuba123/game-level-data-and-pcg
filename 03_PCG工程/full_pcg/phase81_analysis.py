"""Offline analysis only. One genealogy per seed/arm, no reassignment of parent credit."""
from collections import Counter
from functools import lru_cache
from itertools import combinations
from statistics import mean
import networkx as nx
from shapely.affinity import rotate, translate
from shapely.geometry import shape
from .common import read, write, digest
from .phase81_bundle import OUT, check, unpack, demand, independent
from .phase73_report import distribution, measure, volume, graph, select, eligible

SCALES=['large','medium','small']
AXES='SFPDQ'
PATTERNS=['LS','LMS','LLS','LMMS','MS','SS']


def scores(r):
    return {k:(r.get('scores') or {}).get(k) for k in AXES[:-1]}|dict(Q=r.get('Q'))


def change(a,b):
    x,y=scores(a),scores(b)
    return {k:y[k]-x[k] for k in AXES if x[k] is not None and y[k] is not None}


def stats(rows):
    valid=[scores(r) for r in rows if eligible(r)]
    return {k:distribution(v[k] for v in valid) for k in AXES}


def ratio(a,b):
    return a/b if b else None


class Shapes:
    def __init__(self,plans):
        self.plans=plans
        self.graphs=[]
        self.ids={}

    def geometry(self,r):
        layout=self.plans[r['layout_hash']]
        g=graph(layout)
        group=next((j for j,h in enumerate(self.graphs) if nx.is_isomorphic(h,g)),len(self.graphs))
        if group==len(self.graphs):
            self.graphs.append(g)
        pivot=r['genome']['macro']['initial_draw']['pivot_y']
        def side(names):
            return '+' if sum((v['center'][1]-pivot)*v['area'] for v in layout['rooms']
                              if v['id'].startswith(names))>0 else '-'
        return dict(topology=group,rooms=len(g),cycles=layout['topology']['cycles'],
                    orientation=side(('left','north','south'))+side('east'),
                    aspect=layout['metrics']['aspect'],genome_hash=digest(r['genome']))

    @lru_cache(None)
    def polygons(self,key):
        poly=shape(self.plans[key]['floor'])
        aligned=translate(poly,-poly.centroid.x,-poly.centroid.y)
        return poly,[rotate(aligned,a,origin=(0,0)) for a in [0,90,180,270]]

    @lru_cache(None)
    def distances(self,a,b):
        x,xs=self.polygons(a)
        y,ys=self.polygons(b)
        def iou(p,q):
            area=p.intersection(q).area
            return area/(p.area+q.area-area)
        return iou(x,y), max(0,1-max(iou(xs[0],z) for z in ys))

    def diversity(self,rows):
        has=[r for r in rows if r.get('layout_hash')]
        keys=sorted(set(r['layout_hash'] for r in has))
        pairs=[self.distances(a,b) for a,b in combinations(keys,2)]
        return dict(layouts=len(keys),mean_iou=mean(x[0] for x in pairs) if pairs else None,
                    mean_aligned_xor=mean(x[1] for x in pairs) if pairs else None,
                    new_shapes_vs_start=sum(r['novelty']>1e-7 for r in has),
                    topologies=len({r['topology'] for r in has}),
                    rooms=dict(Counter(r['rooms'] for r in has)),cycles=dict(Counter(r['cycles'] for r in has)),
                    orientations=dict(Counter(r['orientation'] for r in has)),
                    aspect=distribution(r['aspect'] for r in has))


def lineage(nodes,timeline):
    final=timeline[-1]['front']
    for i,r in nodes.items():
        kids=[c for c in nodes.values() if i in c['chain'][:-1]]
        valid=[c for c in kids if c['eligible']]
        best=max(valid,key=lambda c:(c['marginal_hv'],c['id']),default=None)
        depth=lambda c:len(c['chain'])-len(r['chain'])
        follow=[dict(id=c['id'],depth=depth(c),generation=c['gen'],status=c['status'],
                     delta=change(r,c),hv=c['marginal_hv']) for c in kids if depth(c)<=3]
        r['future']=dict(remaining=len(timeline)-1-r['gen'],direct=sum(depth(c)==1 for c in kids),
                         descendants=[c['id'] for c in kids],valid=sum(bool(c['layout_hash']) for c in kids),
                         complete=len(valid),entered=sum(c['entered'] for c in kids),
                         final=sum(c['id'] in final for c in kids),best_gain=best['id'] if best else None,
                         best_q=max(valid,key=lambda c:c['Q'])['id'] if valid else None,
                         follow=follow,coverage=sum(c['marginal_hv'] for c in valid),
                         exclusive=timeline[-1]['cumulative_hv']-volume([c for c in nodes.values() if i not in c['chain'][:-1]]))


def pool_summary(rows,nodes):
    ids={i for r in rows for i in r['future']['descendants']}
    # Restrict to actual edited edges in the next three generations for a matched horizon.
    mature=[r for r in rows if r['future']['remaining']>=3 and r['eligible']]
    matched={x['id'] for r in mature for x in r['future']['follow'] if x['generation']-r['gen']<=3}
    return dict(count=len(rows),valid=sum(bool(r['layout_hash']) for r in rows),
                complete=sum(r['eligible'] for r in rows),entered=sum(r['entered'] for r in rows),
                final=sum(r['final'] for r in rows),survived=sum(r['survived'] for r in rows),
                hv=sum(r['marginal_hv'] for r in rows),children=sum(r['future']['direct'] for r in rows),
                descendant_ids=sorted(ids),descendant_gain=sum(nodes[i]['marginal_hv'] for i in sorted(ids)),
                mature=len(mature),late=sum(r['future']['remaining']<3 for r in rows),
                no_future=sum(r['future']['remaining']==0 for r in rows),
                matched_parents=sum(any(x['generation']-r['gen']<=3 for x in r['future']['follow']) for r in mature),
                matched_positive=sum(any(x['generation']-r['gen']<=3 and x['hv']>1e-10
                                         for x in r['future']['follow']) for r in mature),
                matched_gain=sum(nodes[i]['marginal_hv'] for i in sorted(matched)),
                matched_requests=len(matched),matched_valid=sum(bool(nodes[i]['layout_hash']) for i in matched),
                matched_front=sum(nodes[i]['entered'] for i in matched))


def analyze(series,shapes):
    nodes,timeline={},[]
    roots=[r['layout_hash'] for r in series[0]['requests']]
    for gen,b in enumerate(series):
        before=[nodes[i] for i in timeline[-1]['survivors']] if gen else []
        born=[]
        for src in b['requests']:
            r={k:v for k,v in src.items() if k!='genome'}
            parent=nodes[r['parents'][0]] if gen else None
            op=r.get('detail',{}).get('actual_operator') if gen else 'initial'
            scale=r['proposal']['scale'] if gen else 'initial'
            i=r['id']
            chain=(parent['chain'] if gen else [])+[i]
            r.update(gen=gen,eligible=eligible(r),chain=chain,operator=op,scale=scale,
                     pattern=(parent['pattern']+scale[0].upper() if op else parent['pattern']+'-') if gen else '',
                     family=parent['family'] if gen else r['source_id'].split('.')[0],
                     entered=i in b['cumulative_pareto'],survived=i in b['survivors'],
                     final=i in series[-1]['cumulative_pareto'],marginal_hv=0.)
            key=r['layout_hash']
            if key:
                r.update(shapes.geometry(src))
                r['novelty']=min(shapes.distances(x,key)[1] for x in roots)
                if gen:
                    diff=measure(shapes.plans[parent['layout_hash']],shapes.plans[key])
                    diff['partition_xor_m2']=round(diff['partition_xor_m2'],9)
                    r.update(geometry=diff,delta=change(parent,r))
                    if eligible(r):
                        r['marginal_hv']=max(0.,volume([*nodes.values(),r])-volume(list(nodes.values())))
                        r['parent_hv_delta']=volume([r])-volume([parent])
            born.append(r)
            nodes[i]=r
        if gen:
            demand([v['id'] for v in select(before+born,8)]==b['survivors'],'survivor mismatch')
        live=[nodes[i] for i in b['survivors']]
        front=[nodes[i] for i in b['cumulative_pareto']]
        hv=b['cumulative_hv']
        timeline.append(dict(generation=gen,cumulative_hv=hv,current_hv=b['current_hv'],
             delta=hv-timeline[-1]['cumulative_hv'] if gen else 0,front=b['cumulative_pareto'],
             current=b['current_pareto'],survivors=b['survivors'],valid=sum(bool(r['layout_hash']) for r in born),
             complete=sum(r['eligible'] for r in born),live_scores=stats(live),archive_scores=stats(nodes.values()),
             front_scores=stats(front),generation_scores=stats(born),
             generation_diversity=shapes.diversity(born),live_diversity=shapes.diversity(live),
             pareto_diversity=shapes.diversity(front),archive_diversity=shapes.diversity(nodes.values())))
    lineage(nodes,timeline)
    return summarize(nodes,timeline,series)

def summarize(nodes,timeline,series):
    children=[r for r in nodes.values() if r['gen']]
    rated=[r for r in children if r['layout_hash']]
    fresh=[r for r in rated if not r['cached']]
    last=timeline[-1]
    hv=last['cumulative_hv']
    gain=hv-timeline[0]['cumulative_hv']
    def remove(i):
        return independent([v for j,v in nodes.items() if j!=i])[1]
    exclusive={i:max(0.,hv-remove(i)) for i in last['front']}
    # Sensitivity only. Remove each complete lineage in turn without replaying selection.
    branches={r['id']:dict(size=1+len(r['future']['descendants']),
                 without=independent([c for c in nodes.values() if r['id'] not in c['chain']])[1])
              for r in children if r['eligible']}
    most=max(exclusive,key=exclusive.get)
    high=max((r for r in nodes.values() if r['eligible']),key=lambda r:r['Q'])['id']
    def totals(items):
        return {k:sum(r['cost'][k] for r in items)
                for k in ['godot','depthmap','godot_s','depthmap_s','unmeasured_launches']}
    logical=totals(rated)
    actual=totals(fresh)
    sec=logical['godot_s']+logical['depthmap_s']
    demand(abs(sum(r['marginal_hv'] for r in children)-gain)<1e-9,'marginal accounting error')
    def count(field,rows):
        return dict(Counter(r[field] for r in rows))
    def group(field):
        return {k:pool_summary([r for r in children if (r[field] or 'unavailable')==k],nodes)
                for k in sorted({r[field] or 'unavailable' for r in children})}
    def rejection(field):
        return {k:dict(requests=sum(r[field]==k for r in children),rated=sum(r[field]==k for r in rated),
                       rejected=[r['id'] for r in rated if r[field]==k and r['status']=='MECHANISM_INVALID'])
                for k in sorted({r[field] for r in children})}
    complete=[r for r in children if r['eligible']]
    phase=lambda start,end: timeline[end]['cumulative_hv']-timeline[start]['cumulative_hv']
    chains={}
    for pattern in PATTERNS:
        examples=[]
        for r in rated:
            if not r['pattern'].endswith(pattern):
                continue
            chain=r['chain'][-len(pattern)-1:]
            negative=any(nodes[i].get('parent_hv_delta',0)<-1e-10 for i in chain[1:-1])
            origin=nodes[chain[0]]
            examples.append(dict(chain=chain,origin=r['chain'][0],negative=negative,
                         final=r['final'],eligible=r['eligible'],recovered=negative and r['eligible']
                         and volume([r])>volume([origin])+1e-10,
                         dominates_start=r['eligible'] and all(r['scores'][k]>=origin['scores'][k] for k in 'SFPD')
                         and r['scores']!=origin['scores']))
        chains[pattern]=examples
    return dict(nodes=nodes,generations=timeline,net_hv=gain,valid=len(rated),fresh=len(fresh),
             complete=len(complete),status=count('status',children),geometry_status=dict(Counter(
                 r['detail']['status'] for r in children)),actual=actual,logical=logical,
             geometry_s=sum(r['geometry_seconds'] for r in children),
             elapsed_including_halts_s=series[-1]['end']-series[1]['start'],
             hv_per_request=ratio(gain,len(children)),hv_per_layout=ratio(gain,len(rated)),
             hv_per_1000s=ratio(gain*1000,sec),scheduled_scales=count('scale',children),
             actual_scales=count('scale',[r for r in children if r['operator']]),
             evaluated_scales=count('scale',rated),complete_scales=count('scale',complete),
             planned_operators=dict(Counter(r['detail']['planned_operator'] for r in children)),
             replacements=dict(Counter(r['detail']['replacement_reason'] for r in children
                                        if r['detail']['replacement_reason'])),
             operators=group('operator'),scales=group('scale'),chains=chains,
             stages=[phase(a,b) for a,b in [(0,2),(2,5),(5,8)] if b<len(timeline)],
             auc=sum((a['cumulative_hv']+b['cumulative_hv'])/2 for a,b in zip(timeline,timeline[1:])),
             risk={k:rejection(k) for k in ['family','scale']},
             sensitivity=dict(exclusive=exclusive,branches=branches,largest=most,no_largest=remove(most),
                 share=ratio(exclusive[most],gain),best_q=high,no_best_q=remove(high),
                 families=count('family',[nodes[i] for i in last['front']]),
                 roots=dict(Counter(nodes[i]['chain'][0] for i in last['front']))))


def main():
    _,plans=check(OUT,False)
    index=read(OUT/'bundle.json')
    spec=read(OUT/'registration.json')
    runs=unpack(OUT/'generations.json.gz',index['generations'])
    shapes=Shapes(plans)
    pairs={}
    for seed,arms in runs.items():
        groups={a:analyze(rows,shapes) for a,rows in arms.items()}
        b,c=[groups[a]['generations'] for a in 'BC']
        diffs=[y['cumulative_hv']-x['cumulative_hv'] for x,y in zip(b,c)]
        pairs[seed]=dict(groups=groups,deltas=diffs,relative=diffs[-1]/b[-1]['cumulative_hv'],
                        auc_delta=groups['C']['auc']-groups['B']['auc'])
        print(seed,diffs,flush=True)
    finals=[p['deltas'][-1] for p in pairs.values()]
    write(OUT/'summary.json',dict(pairs=pairs,config=spec['config'],schedule=spec['schedule'],
          ledger=read(OUT/'completed.json')['ledger'],registration=index['registration'],
          mean_delta=mean(finals),delta_range=[min(finals),max(finals)],wins=sum(v>0 for v in finals)))
    check()


if __name__=='__main__':
    main()
