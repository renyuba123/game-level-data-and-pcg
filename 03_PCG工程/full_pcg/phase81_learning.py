"""Prepare offline research records, never fit a model or feed future labels to search."""
from collections import Counter
from .common import read,write,digest
from .phase81_bundle import OUT,check,pack,unpack,demand
from .phase81_analysis import scores
from .shell_genome import graph


def events(summary,plans,archives):
    for seed,pair in summary['pairs'].items():
        for arm,group in pair['groups'].items():
            nodes=group['nodes']
            raw={r['id']:r for b in archives[seed][arm] for r in b['requests']}
            for key,r in nodes.items():
                gen=r['gen']
                if not gen:
                    continue
                p=nodes[r['parents'][0]]
                previous=group['generations'][gen-1]
                floor=plans[p['layout_hash']]
                d=r['detail']
                mutation=d.get('mutation',{})
                uid=f"{seed}/{arm}/{key}"
                state=dict(parent=p['id'],parent_hash=p['layout_hash'],genome_version=raw[p['id']]['genome']['schema'],
                           rooms=p['rooms'],areas={v['id']:v['area'] for v in floor['rooms']},
                           adjacency=sorted(sorted(e) for e in graph(floor).edges),cycles=p['cycles'],
                           aspect=p['aspect'],orientation=p['orientation'],bounds=floor['bounds'],area=floor['area'],
                           scores=scores(p),generation=gen,weight=r['parent_weight'],branch=r['branch'],
                           availability=r['available_wings'],prior={k:previous[k] for k in
                           ['generation','survivors','front','current_hv','cumulative_hv','live_scores','live_diversity']})
                # Only planned action is known at decision time. Even successful trial parameters are post hoc.
                action=dict(scale=r['scale'],operator=d['planned_operator'])
                execution=dict(actual_scale=r['scale'] if r['operator'] else None,operator=r['operator'],
                         region=mutation.get('changed_rooms',d.get('affected_rooms')),
                         parameters=mutation.get('parameters',d.get('parameter_edit')),
                         trials=d.get('trials',d.get('failures',[])),attempts=d['attempts'],
                         replacement=d['replacement_reason'],detail_ref=uid)
                if d.get('operation') and r['layout_hash']:
                    def changed(section, field):
                        def get(node):
                            values=raw[node]['genome'][section][field]
                            return {v['id']:v for v in values} if field=='portals' else dict(values)
                        a,b=get(p['id']),get(key)
                        return {name:dict(before=a.get(name),after=b.get(name)) for name in sorted(set(a)|set(b))
                                if a.get(name)!=b.get(name)}
                    execution.update(parameters=dict(operation=d['operation'],portals=changed('micro','portals'),
                                     partitions=changed('meso','partitions')),
                                     region=d['affected_rooms'] or d['operation'][1:])
                result=dict(status=r['status'],geometry=d['status'],valid=bool(r['layout_hash']),
                       duplicate=d['status'] in ['ancestor_duplicate','duplicate'],
                       rejected=r['status']=='MECHANISM_INVALID',complete=r['eligible'],scores=scores(r),
                       delta=r.get('delta'),marginal_hv=r['marginal_hv'],geometry_seconds=r['geometry_seconds'],
                       cache=r.get('cached'),cost=r.get('cost'),child_hash=r['layout_hash'],
                       future=r['future'],entered=r['entered'],final=r['final'])
                yield dict(id=uid,seed=int(seed),arm=arm,family=r['family'],root=nodes[r['chain'][0]]['source_id'],
                           protocol=summary['config']['combat_protocol'],registration=summary['registration'],
                           state=state,action=action,execution=execution,result=result)


def validate(rows,summary):
    expected={f"{s}/{a}/{i}" for s,p in summary['pairs'].items() for a,g in p['groups'].items()
              for i,r in g['nodes'].items() if r['gen']}
    demand(len(rows)==len(expected) and {r['id'] for r in rows}==expected,'missing, duplicate or untracked request')
    families={}
    for row in rows:
        seed,arm,i=row['id'].split('/')
        g=summary['pairs'][seed]['groups'][arm]
        n=g['nodes'][i]
        parent=g['nodes'][n['parents'][0]]
        state=row['state']
        demand(state['prior']['generation']==n['gen']-1 and state['scores']==scores(parent)
               and state['parent_hash']==parent['layout_hash'] and parent['gen']<n['gen']
               and row['family']==parent['family'] and row['result']['scores']==scores(n)
               and row['result']['complete']==n['eligible'] and row['execution']['attempts']<=8,
               'state, time or label mismatch')
        demand(row['action']==dict(scale=n['proposal']['scale'],operator=n['proposal']['operator'])
               and row['result']['marginal_hv']==n['marginal_hv'] and row['result']['future']==n['future']
               and row['execution']['operator']==n['operator'] and
               (not n['layout_hash'] or row['execution']['parameters'] is not None),
               'action or credit differs')
        for key in (state['parent_hash'],row['result']['child_hash']):
            if key:
                demand(families.setdefault(key,row['family'])==row['family'],'hash overlaps family split')
        demand(set(row['action'])=={'scale','operator'} and
               not set(state)&{'final','cost','delta','future','marginal_hv','child_hash','attempts'},
               'post-decision leakage')
    return dict(records=len(rows),families=dict(Counter(r['family'] for r in rows)),
                unique_layouts=len(families),status=dict(Counter(r['result']['status'] for r in rows)),
                operator=dict(Counter(r['action']['operator'] for r in rows)),
                censored=sum(r['result']['future']['remaining']<3 for r in rows),
                no_followup=sum(r['result']['future']['remaining']==0 for r in rows),
                complete=sum(r['result']['complete'] for r in rows),
                no_parameters=sum(r['execution']['parameters'] is None for r in rows),
                complete_without_parameters=[r['id'] for r in rows if r['result']['valid']
                                             and r['execution']['parameters'] is None])


def main():
    summary,plans=check()
    archive=unpack(OUT/'generations.json.gz',read(OUT/'bundle.json')['generations'])
    rows=list(events(summary,plans,archive))
    stats=validate(rows,summary)
    demand(len(rows)==256,'incomplete')
    h=pack(OUT/'learning.json.gz',rows)
    demand(digest(unpack(OUT/'learning.json.gz',h))==digest(rows),'round trip failed')
    write(OUT/'quality.json',stats|dict(sha256=h,registration=summary['registration']))
    print(stats)


if __name__=='__main__':
    main()
