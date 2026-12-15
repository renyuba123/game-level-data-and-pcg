"""Evidence-only resume hook for repeated through crossings after a timer overwrite."""
import argparse
from math import dist
from .phase81_incidents import engine,decide,OUT,resume
from .phase81_resume import exposure
from .common import read,digest
from combat_pcg.contracts import require


def reviewed(base,key,result):
    gate=result['mechanism_gate']
    if gate['passed'] or base.name in ['7212027-B-4-00','7212027-B-4-07']:
        return decide(base,key,result)
    folder=base/'layouts'/key
    flags=[]
    for case,why in gate['findings'].items():
        path,=[p.parent for p in folder.glob('attempts/*/launch.json') if read(p)['kind']==case]
        m=read(path/'case_evidence.json')['metrics']
        if not m['door_violations']:
            return decide(base,key,result)
        ep=read(path/'result.json')
        windows=exposure(ep['events'])
        if not windows:
            return decide(base,key,result)
        require(why==['navigation_or_collision_violation'] and result['status']=='ERROR'
                and result['scores'] is None and not any(m['wall_interior_frames'].values()) and
                not any(m[k] for k in ['navigation_warnings','stall_s','oscillation_s','overlong_boss_step_frames'])
                and engine.sha(path/'result.json')==gate['episode_hashes'][case]
                and read(folder/'packages'/f'{key}.json')['layout']['seed']==1860723489,'new family or mechanism')
        for v in m['door_violations']:
            step=v['step']
            pid=v['portal']
            track=[x['p'] for x in ep['frames'][step-2:step]]
            last=max((a['step'] for a in ep['events'] if a['kind']=='squeeze_end'
                      and a['data']['id']==pid and a['step']<step),default=-1)
            found=[x for x in windows if x['first']==pid and x['start']==last]
            require(v['actor']=='player' and v['kind']=='through' and found and step-last>91
                    and pid not in ep['frames'][step-1]['opened'] and dist(*track)<=5/60+.00001,
                    'other crossing incident '+case)
            flags.append(dict(case=case,violation=v,track=track,window=found,episode=gate['episode_hashes'][case]))
    require(flags,'missing crossing evidence')
    return dict(status='MECHANISM_INVALID',scores=None,Q=None,
                review=dict(schema='phase81-overwrite-rejection/1',layout=key,gate=digest(gate),
                            certificate=engine.sha(folder/'result_certificate.json'),flags=flags))


engine.adjudicate=reviewed


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('mode',choices=['resume'])
    parser.parse_args()
    engine.lockfile(OUT/'review05.json',dict(previous=engine.sha(OUT/'review04.json'),
        errors=[engine.sha(OUT/f'run0{n}.err') for n in [5,6]],
        code={f:engine.sha(engine.ROOT/'full_pcg'/f) for f in
              ['phase81_recovery.py','phase81_incidents.py','phase81_clearance.py']}))
    resume()
