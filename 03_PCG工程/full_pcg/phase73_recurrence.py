"""Additive system risk review after a second contact incident, no new battle."""
from math import dist
from .common import ROOT, read, write, digest
from .phase73_run import OUT, writer_lock
from .phase73_integrity import certified, budget
from .multiscale_audit import sha
from .phase73_contact import KEY
from combat_pcg.contracts import require


def review():
    pending = OUT/'A/requests/03-07.pending.json'
    key = read(pending)['layout_hash']
    target = OUT/'layouts'/key
    cert = target/'result_certificate.json'
    require(sha(cert)=='b3ac8d0adefd3c241f419aaff5eaa5d7c9b3505fad66eeb243c15193543ddb7d','unknown failure')
    original = OUT/'resume_protocol.json'
    require(sha(original)=='dabaee9ad313cdf5121f7f39e030119a018c51d35b67ab73bdc665a04fb60e1f','previous changed')
    score = certified(target,read(target/'evaluation_protocol.json'))
    gate = score['mechanism_gate']
    require(gate['findings']=={key+'/supply_3':['navigation_or_collision_violation']},'additional incident')
    p = OUT/'diagnosis/contact_v2_12.json'
    probe = read(p)
    raw = p.parent/'attempts'/probe['attempt']/'result.json'
    source = target/'attempts/12/result.json'
    baseline, observed = read(source), read(raw)
    require(sha(raw)==probe['probe'] and sha(source)==probe['source'] and
            all(baseline[k]==observed[k] for k in ('events','frames','navigation')), 'replay differs')
    frame = next(r for r in observed['records'] if r['step']==2220)
    require(frame['collider']=='Player' and frame['start']==frame['target']==frame['boss_before']
            and dist(frame['zero_motion_travel'],frame['position_delta'])<1e-6
            and dist(frame['start'],frame['player_before'])+dist(frame['start'],frame['after'])<=.93,
            'unexplained contact')
    def gates(k):
        plan = read(OUT/'layouts'/k/'packages'/f'{k}.json')['layout']
        return [p for p in plan['portals'] if p['kind']=='through' and 'east_high' in (p['a'],p['b'])]
    require(gates(KEY) and gates(KEY)==gates(key),'different through interface')
    ledger=budget(OUT,read(OUT/'registration.json')['config'])
    require(ledger==dict(layouts=24,depthmap=240,godot=289),'unexpected ledger')
    output=OUT/'recurrence_review.json'
    require(not output.exists(),'review already registered')
    write(output,dict(schema='phase73-recurrence/1',previous_sha256=sha(original),carry_over=ledger,
         diagnostics=5,rule='Same inherited east_high through interfaces. Reject exact reviewed evidence only.',
         quarantine=dict(layout=key,gate_digest=digest(gate),certificate=sha(cert)),
         anchors={file.relative_to(OUT).as_posix():sha(file) for file in (raw,p,pending)},
         code={name:sha(ROOT/'full_pcg'/name) for name in ('phase73_run.py','phase73_integrity.py')}))


if __name__=='__main__':
    with writer_lock(OUT):
        review()
