"""Manual, certificate-specific rejection of an independently reviewed recurrence.

This writes no score and is never called by the experiment runner.
"""
import argparse
from math import dist
from combat_pcg.contracts import require
from .common import read, write, digest
from .phase73_run import OUT, writer_lock
from .phase73_integrity import certified, budget
from .phase73_audit import scan
from .multiscale_audit import sha


def review(slot, certificate, note):
    arm, generation, index = slot.split('-')
    require(arm in ('A','B','C') and index.isdigit(), 'invalid slot')
    pending = OUT/arm/'requests'/f'{int(generation):02}-{index}.pending.json'
    r = read(pending)
    require(r['id']==slot and not pending.with_name(pending.name.replace('.pending','')).exists(),
            'must be a paused slot')
    key = r['layout_hash']
    target = OUT/'layouts'/key
    cert = target/'result_certificate.json'
    require(sha(cert)==certificate, 'wrong certificate')
    result = certified(target,read(target/'evaluation_protocol.json'))
    gate = result['mechanism_gate']
    require(result['status']=='ERROR' and not gate['passed'] and result['scores'] is None,
            'not a mechanism rejection')
    reference = OUT/'diagnosis/screen_684.json'
    known = [f for ep in read(reference)['episodes_detail'] for f in ep['flags']]
    layout = read(target/'packages'/f'{key}.json')['layout']
    portals = {p['id']:p for p in layout['portals']}
    flags, files = {}, [pending,reference]
    for p in target.glob('attempts/*/result.json'):
        case = read(p.parent/'launch.json')['kind']
        finding = scan(p,gate['episode_hashes'][case])
        if not finding['flags']:
            continue
        proof = p.parent/'case_evidence.json'
        metrics = read(proof)['metrics']
        require(not any(metrics[k] for k in ('door_violations','stall_s','oscillation_s',
                'navigation_warnings')) and not any(metrics['wall_interior_frames'].values()) and
                metrics['overlong_boss_step_frames']==[f['step'] for f in finding['flags']],
                'unexplained movement or other failure')
        files.append(proof)
        for f in finding['flags']:
            n = f['nav']
            require(n['selection']==dict(reason='player_contact_stop',safe_prefix_m=0)
                    and f['active_target_delta']==0 and f['radial_cos']>.99999
                    and n['collisions']==[dict(body='Player',layer=16)]
                    and portals[n['smashing']]['kind']=='through'
                    and 0<f['motion']<=f['overlap']
                    and abs(f['motion']-.8704*(f['overlap']+.001))<1e-6,
                    'contact differs from observed recovery signature')
            f['nearest_probe_m'] = min(dist(n['selected'],x['nav']['selected']) for x in known)
        flags[case]=finding['flags']
    require(flags and gate['findings']=={case:['navigation_or_collision_violation'] for case in flags},
            'other findings require system review')
    reviews = sorted(OUT.glob('risk_review_*.json'))
    previous = reviews[-1]
    output = OUT/f'risk_review_{len(reviews)+3:02}.json'
    require(not output.exists() and note.strip(), 'review requires a new file and case notes')
    write(output,dict(schema='phase73-risk-review/1',previous_sha256=sha(previous),
          carry_over=budget(OUT,read(OUT/'registration.json')['config']),diagnostics=6,
          slot=slot, flags=flags, rule=note, code={},
          quarantine=dict(layout=key,gate_digest=digest(gate),certificate=certificate),
          anchors={p.relative_to(OUT).as_posix():sha(p) for p in files}))


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    for name in ('slot','certificate','note'):
        parser.add_argument(name)
    with writer_lock(OUT):
        review(**vars(parser.parse_args()))
