"""Explicit local incident review ledger. No exemption can produce a selectable candidate."""
import argparse
from .phase81_clearance import engine,OUT,screen,main as resume
from .phase73_audit import scan
from .phase73_integrity import certified
from .common import read,digest
from combat_pcg.contracts import require


def evidence(folder,result):
    gate=result['mechanism_gate']
    require(not gate['passed'] and result['scores'] is None and result['status']=='ERROR','not an error')
    layout=read(folder/'packages'/f'{folder.name}.json')['layout']
    require(layout['seed']==1860723489,'new family')
    portals={p['id']:p['kind'] for p in layout['portals']}
    flags={}
    for case,why in gate['findings'].items():
        path,=[p for p in folder.glob('attempts/*/result.json') if read(p.parent/'launch.json')['kind']==case]
        metrics=read(path.parent/'case_evidence.json')['metrics']
        frames=scan(path,gate['episode_hashes'][case])['flags']
        require(why==['navigation_or_collision_violation'] and frames and
                not any(metrics['wall_interior_frames'].values()) and not any(metrics[k] for k in
                ['stall_s','oscillation_s','navigation_warnings','door_violations']),'unexpected finding')
        for f in frames:
            nav=f['nav']
            require(nav['selection']==dict(reason='player_contact_stop',safe_prefix_m=0)
                    and nav['collisions']==[dict(body='Player',layer=16)] and f['active_target_delta']==0
                    and f['radial_cos']>.99999 and 0<f['motion']<=f['overlap']
                    and portals.get(nav['smashing'])=='through','not door contact')
            f['residual_m']=f['motion']-.8704*(f['overlap']+.001)
        flags[case]=frames
    require(flags,'empty')
    return dict(schema='phase81-manual-rejection/1',layout=folder.name,flags=flags,gate=digest(gate),
                certificate=engine.sha(folder/'result_certificate.json'))


def decide(base,key,result):
    path=OUT/'incidents'/(key+'.json')
    if not path.exists():
        return screen(base,key,result)
    record=read(path)
    rejection=evidence(base/'layouts'/key,result)
    require(record['rejection']==rejection and record['code']==engine.sha(engine.ROOT/'full_pcg/phase81_incidents.py')
            and record['previous']==engine.sha(OUT/'review04.json'),'review changed')
    return dict(status='MECHANISM_INVALID',scores=None,Q=None,review=rejection)


engine.adjudicate=decide


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('mode',choices=['reject','resume'])
    parser.add_argument('--owner')
    parser.add_argument('--key')
    parser.add_argument('--finding')
    args=parser.parse_args()
    if args.mode=='resume':
        resume()
    else:
        with engine.writer_lock(OUT):
            require(args.finding and args.key and args.owner,'missing review')
            folder,=(OUT/'e'/args.owner/'layouts').iterdir()
            require(folder.name==args.key,'wrong candidate')
            result=certified(folder,read(folder/'evaluation_protocol.json'))
            rejection=evidence(folder,result)
            engine.lockfile(OUT/'incidents'/(folder.name+'.json'),dict(rejection=rejection,
                     previous=engine.sha(OUT/'review04.json'),finding=args.finding,
                     code=engine.sha(engine.ROOT/'full_pcg/phase81_incidents.py')))
