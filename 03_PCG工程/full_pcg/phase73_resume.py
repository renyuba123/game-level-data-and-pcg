"""One-time additive registration of the reviewed incident. Never rewrite the baseline."""
from math import dist
from .common import ROOT, read, write, digest
from .phase73_contact import KEY
from .phase73_run import OUT, writer_lock
from .phase73_integrity import budget, ORIGINAL
from .multiscale_audit import sha
from combat_pcg.contracts import require


def review():
    audit = OUT/'diagnosis/screen_468.json'
    require(sha(audit)=='44ab948ebdc4a789dcb7d3b49e056e1f698ffeeed84479d9d77153b167c37e3c', 'screen changed')
    flags = [(ep,flag) for ep in read(audit)['episodes_detail'] for flag in ep['flags']]
    require(len(flags)==3 and {ep['layout'] for ep,_ in flags}=={KEY},'nonlocal failure')
    anchors = [audit, OUT/'A/requests/03-04.pending.json']
    for ep,f in flags:
        receipt = OUT/'diagnosis'/('contact_v2_02.json' if ep['case']=='output_1' else 'contact_v2_10.json')
        probe = read(receipt)
        raw = receipt.parent/'attempts'/probe['attempt']/'result.json'
        require(sha(raw)==probe['probe'] and probe['source']==ep['sha256'] and
                probe['records']==read(raw)['records'] and all(probe['matched'].values()),'replay mismatch')
        record = next(r for r in probe['records'] if r['step']==f['step'])
        require(record['recovered'] and record['start']==record['target']==record['boss_before']
                and record['collider']=='Player' and f['radial_cos']>.99999
                and f['motion']<=f['overlap'] and f['active_target_delta']==0
                and dist(record['position_delta'],record['zero_motion_travel'])<1e-6
                and record['after']==f['nav']['boss_after'], 'unexplained movement')
        anchors.extend([receipt,raw])
    return anchors


def register():
    with writer_lock(OUT):
        anchors = review()
        original = OUT/'registration.json'
        require(sha(original)==ORIGINAL,'original changed')
        cfg = read(original)['config']
        ledger = budget(OUT,cfg)
        require(ledger=={'layouts':21,'godot':253,'depthmap':210}, 'unexpected carry-over')
        target = OUT/'layouts'/KEY
        cert = sha(target/'result_certificate.json')
        require(cert=='8a34068fdb1d5d8c00cc5c9d9caddbd73579c3084e31650def5142e886bcc5d0','certificate changed')
        output = OUT/'resume_protocol.json'
        require(not output.exists(), 'already registered')
        write(output,dict(schema='phase73-quarantine/1',base_sha256=ORIGINAL,
            rule='Exclude only reviewed certificate; stop on every unknown failure including recurrence',
            carry_over=ledger, diagnostics=len(list(OUT.glob('diagnosis/attempts/*/launch.json'))),
            anchors={p.relative_to(OUT).as_posix():sha(p) for p in anchors},
            quarantine=dict(layout=KEY,certificate=cert,gate_digest=digest(read(target/'result.json')['mechanism_gate'])),
            code={name:sha(ROOT/'full_pcg'/name) for name in
                  ('phase73_engine.py','phase73_run.py','phase73_integrity.py','phase73_nav4.py')}))


if __name__ == '__main__':
    register()
