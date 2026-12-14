"""Bounded resumption after the cross-family pause, preserving signed G1–G5 decisions."""
import argparse
from .phase81_recovery import engine,OUT,reviewed,resume
from .phase81_review import difference
from .phase81_risk import evaluate
from .phase81_gate import recurrence
from .phase73_audit import scan
from .common import read,digest
from combat_pcg.contracts import require


def quarantine(base,key,result):
    folder=base/'layouts'/key
    gate=result['mechanism_gate']
    if gate['passed'] or base.name=='7212027-B-3-07':
        return reviewed(base,key,result)
    package=read(folder/'packages'/f'{key}.json')['layout']
    seed=package['seed']
    require(seed in [1412023969,1860723489] and not result['scores'] and result['status']=='ERROR',
            'new family or invalid outcome')
    warning=all(v==['navigation_warning'] for v in gate['findings'].values())
    if not warning and seed==1860723489:
        return reviewed(base,key,result)
    flags={}
    if warning:
        delta=difference(folder)
        require(seed==1860723489 and delta and len(gate['findings'])==12 and
                all(x[0]==0 and x[1]==2 and x[2] for x in delta.values()),'new grid failure')
        for path in sorted(folder.glob('attempts/*/case_evidence.json')):
            rec=read(path)
            m=rec['metrics']
            require(m['navigation_warnings']==['WARNING: Navigation region synchronization had 2 edge error(s).']*len(delta)
                    and not any(m[k] for k in ('door_violations','stall_s','oscillation_s','overlong_boss_step_frames'))
                    and not any(m['wall_interior_frames'].values()),'compound warning')
            flags[rec['case']]=dict(raster=delta,episode=rec['sha256'])
    else:
        portals={p['id']:p['kind'] for p in package['portals']}
        for case,why in gate['findings'].items():
            path,=[p for p in folder.glob('attempts/*/result.json') if read(p.parent/'launch.json')['kind']==case]
            m=read(path.parent/'case_evidence.json')['metrics']
            frames=scan(path,gate['episode_hashes'][case])['flags']
            require(why==['navigation_or_collision_violation'] and frames
                    and [f['step'] for f in frames]==m['overlong_boss_step_frames']
                    and all(recurrence(f,portals) for f in frames)
                    and not any(m[k] for k in ('door_violations','stall_s','oscillation_s','navigation_warnings'))
                    and not any(m['wall_interior_frames'].values()),'other family failure '+case)
            flags[case]=frames
    require(flags.keys()==gate['findings'].keys(),'missing failure proof')
    return dict(status='MECHANISM_INVALID',scores=None,Q=None,
                review=dict(schema='phase81-raster-rejection/1' if warning else 'phase81-contact-rejection/2',
                            layout=key,gate=digest(gate),certificate=engine.sha(folder/'result_certificate.json'),
                            flags=flags))


engine.adjudicate=quarantine


def certify():
    snapshot=read(OUT/'risk_101.json')
    require(len(snapshot['sample'])==101 and sum(g['episodes'] for g in snapshot['groups'].values())==1212,
            'risk review incomplete')
    for key,group in snapshot['groups'].items():
        if key.endswith('/pass'):
            require(not any(group[k] for k in ('overlong','warnings','violations','wall','raster_changed')),
                    'system review required')
    for owner in ('7212027-C-6-01','7212027-C-6-06'):
        folder,=(OUT/'e'/owner/'layouts').iterdir()
        require(evaluate(folder)==snapshot['sample'][owner],'snapshot changed')
        quarantine(folder.parents[1],folder.name,read(folder/'result.json'))
    prev=read(OUT/'review05.json')
    require(all(engine.sha(engine.ROOT/'full_pcg'/k)==v for k,v in prev['code'].items()),
            'previous review changed')
    engine.lockfile(OUT/'review06.json',dict(previous=engine.sha(OUT/'review05.json'),
                  risk=engine.sha(OUT/'risk_101.json'),error=engine.sha(OUT/'run07.err'),
                  code={n:engine.sha(engine.ROOT/'full_pcg'/n) for n in ['phase81_risk.py','phase81_continue.py']}))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['resume'])
    parser.parse_args()
    certify()
    resume()
