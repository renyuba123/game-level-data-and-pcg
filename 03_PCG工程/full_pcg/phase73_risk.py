"""Register only the independently replayed B G3 contact after joint review."""
from math import dist

from combat_pcg.contracts import require
from .common import ROOT, read, write, digest
from .phase73_run import OUT, writer_lock
from .phase73_integrity import certified, budget
from .multiscale_audit import sha


def review():
    pending = OUT/'B/requests/03-00.pending.json'
    key = read(pending)['layout_hash']
    target = OUT/'layouts'/key
    cert = target/'result_certificate.json'
    previous = OUT/'recurrence_review.json'
    require(sha(cert)=='99d8d30bf609276204ee6532149ece9188338f112de497377eeb39d576d837bd'
            and sha(previous)=='ee19226e1144d8395cf90340c8a1b34d9b31f963f325b9babe218bf120cd9b8f',
            'unexpected evidence')
    gate = certified(target,read(target/'evaluation_protocol.json'))['mechanism_gate']
    require(gate['findings']=={key+'/output_3':['navigation_or_collision_violation']},'additional incident')
    p = OUT/'diagnosis/contact_v2_04.json'
    probe = read(p)
    raw = p.parent/'attempts'/probe['attempt']/'result.json'
    source = target/'attempts/04/result.json'
    baseline, observed = read(source), read(raw)
    require(sha(raw)==probe['probe'] and sha(source)==probe['source'] and
            all(baseline[k]==observed[k] for k in ('events','frames','navigation')), 'replay differs')
    screen = OUT/'diagnosis/screen_684.json'
    flags = [f for episode in read(screen)['episodes_detail'] for f in episode['flags']]
    require(len(flags)==6 and all(f['radial_cos']>.99999 and f['motion']<=f['overlap']
            and f['active_target_delta']<1e-6 and f['nav']['smashing']
            and f['nav']['selection']['reason']=='player_contact_stop' for f in flags),
            'wider risk review needed')
    for step in (1530,1534):
        r = next(x for x in observed['records'] if x['step']==step)
        require(r['collider']=='Player' and r['start']==r['target']==r['boss_before']
                and dist(r['zero_motion_travel'],r['position_delta'])<1e-6
                and dist(r['start'],r['player_before'])+dist(r['start'],r['after'])<=.93,
                'unexplained contact')
    ledger=budget(OUT,read(OUT/'registration.json')['config'])
    require(ledger==dict(layouts=39,depthmap=390,godot=469),'unexpected ledger')
    output=OUT/'risk_review_03.json'
    require(not output.exists(),'review already registered')
    write(output,dict(schema='phase73-risk-review/1',previous_sha256=sha(previous),carry_over=ledger,
         diagnostics=6,rule='Different through interface, same recovery signature. Reject certified layout only.',
         quarantine=dict(layout=key,gate_digest=digest(gate),certificate=sha(cert)),
         anchors={file.relative_to(OUT).as_posix():sha(file) for file in (raw,p,pending,screen)},
         code={'phase73_integrity.py':sha(ROOT/'full_pcg/phase73_integrity.py')}))


if __name__=='__main__':
    with writer_lock(OUT):
        review()
