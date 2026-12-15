"""Case-specific post-audit refusal register for either known family."""
import argparse
from .phase81_grid import engine,OUT,guard,certify,resume
from .phase73_audit import scan
from .phase73_integrity import certified
from .common import read,digest
from combat_pcg.contracts import require


def contact(folder,result):
    layout=read(folder/'packages'/(folder.name+'.json'))['layout']
    require(layout['seed'] in (1412023969,1860723489) and result['status']=='ERROR'
            and result['scores'] is None,'invalid review subject')
    portals={v['id']:v['kind'] for v in layout['portals']}
    gate=result['mechanism_gate']
    flags={}
    for case,kind in gate['findings'].items():
        path,=[p.parent for p in folder.glob('attempts/*/launch.json') if read(p)['kind']==case]
        metrics=read(path/'case_evidence.json')['metrics']
        require(not any(metrics[k] for k in ('door_violations','stall_s','oscillation_s','navigation_warnings'))
                and not any(metrics['wall_interior_frames'].values()),'second finding')
        frames=scan(path/'result.json',gate['episode_hashes'][case])['flags']
        require(kind==['navigation_or_collision_violation'] and frames and
                metrics['overlong_boss_step_frames']==[f['step'] for f in frames],'not step flags')
        for f in frames:
            n=f['nav']
            require(n['selection']==dict(reason='player_contact_stop',safe_prefix_m=0)
                    and f['active_target_delta']==0 and f['radial_cos']>.99999
                    and n['collisions']==[dict(body='Player',layer=16)]
                    and portals.get(n['smashing'])=='through' and 0<f['motion']<=f['overlap'],'not radial contact')
            f['residual_m']=f['motion']-.8704*(f['overlap']+.001)
        flags[case]=frames
    require(flags and not gate['passed'],'no failure')
    return dict(status='MECHANISM_INVALID',scores=None,Q=None,review=dict(schema='phase81-reviewed-step/1',
                certificate=engine.sha(folder/'result_certificate.json'),layout=folder.name,gate=digest(gate),flags=flags))


def resolve(base,key,result):
    file=OUT/'contact'/f'{key}.json'
    if not file.exists():
        return guard(base,key,result)
    record=read(file)
    actual=contact(base/'layouts'/key,result)
    require(record['verdict']==actual and record['code']==engine.sha(engine.ROOT/'full_pcg/phase81_manual.py')
            and record['prior']==engine.sha(OUT/'review07.json'),'different certificate')
    return actual


engine.adjudicate=resolve


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('action',choices=['reject','resume'])
    p.add_argument('--owner')
    p.add_argument('--key')
    p.add_argument('--finding')
    args=p.parse_args()
    require(read(OUT/'review07.json')['code']==engine.sha(engine.ROOT/'full_pcg/phase81_grid.py'),'audit changed')
    if args.action=='resume':
        certify()
        resume()
    else:
        with engine.writer_lock(OUT):
            folder,=(OUT/'e'/args.owner/'layouts').iterdir()
            require(args.finding and folder.name==args.key,'bind to exact receipt')
            verdict=contact(folder,certified(folder,read(folder/'evaluation_protocol.json')))
            engine.lockfile(OUT/'contact'/f'{folder.name}.json',dict(verdict=verdict,finding=args.finding,
                    prior=engine.sha(OUT/'review07.json'),code=engine.sha(engine.ROOT/'full_pcg/phase81_manual.py')))
