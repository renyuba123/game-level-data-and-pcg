"""Only reject a certified recurrence in the known family; never grant an exception."""
from combat_pcg.contracts import require
from .common import read, digest
from .multiscale_audit import sha
from .phase73_audit import scan


def recurrence(f, portals):
    n=f['nav']
    return (n['selection']==dict(reason='player_contact_stop', safe_prefix_m=0)
            and f['active_target_delta']==0 and f['radial_cos']>.99999
            and n['collisions']==[dict(body='Player',layer=16)]
            and portals.get(n['smashing'])=='through'
            and 0<f['motion']<=f['overlap']
            and abs(f['motion']-.8704*(f['overlap']+.001))<1e-6)


def adjudicate(base,key,result):
    gate=result['mechanism_gate']
    if gate['passed']:
        require(result['status'] in ('COMPLETE_DRAFT','UNCERTAIN'),'not a certified outcome')
        return {k:result[k] for k in ('status','scores','Q')}
    target=base/'layouts'/key
    layout=read(target/'packages'/f'{key}.json')['layout']
    require(layout['seed']==1860723489 and result['status']=='ERROR' and result['scores'] is None,
            'new family or error: system review needed')
    portals={p['id']:p['kind'] for p in layout['portals']}
    flags={}
    for case in gate['findings']:
        paths=[p for p in target.glob('attempts/*/result.json') if read(p.parent/'launch.json')['kind']==case]
        path,=paths
        m=read(path.parent/'case_evidence.json')['metrics']
        frames=scan(path,gate['episode_hashes'][case])['flags']
        require(frames and [r['step'] for r in frames]==m['overlong_boss_step_frames']
                and not any(m[k] for k in ('door_violations','stall_s','oscillation_s','navigation_warnings'))
                and not any(m['wall_interior_frames'].values())
                and all(recurrence(f,portals) for f in frames)
                and gate['findings'][case]==['navigation_or_collision_violation'],
                'novel failure: preserve certificate and pause '+case)
        flags[case]=frames
    require(flags,'missing findings')
    return dict(status='MECHANISM_INVALID',scores=None,Q=None,
                review=dict(schema='contact-rejection/81.1',layout=key,gate=digest(gate),
                            certificate=sha(target/'result_certificate.json'),flags=flags))

