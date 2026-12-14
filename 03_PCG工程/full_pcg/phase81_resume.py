"""Second incident review: quarantine two audited crossings. Never approve a failed gate."""
from math import dist
import argparse
from .phase81_review import OUT,REG,engine,checked
from .phase81_doors import overlaps
from .phase73_integrity import certified
from .common import read,digest
from combat_pcg.contracts import require

CASES={'7212027-B-4-00':[('supply_2','gate_8',1807,1715)],
       '7212027-B-4-07':[('occlusion_2','gate_5',1627,1165),('occlusion_3','gate_5',1539,1165)]}


def exposure(events):
    return [x for x in overlaps(events) if not any(
        a['kind']=='portal_open' and a['data']['id']==x['first']
        and a['step']<=x['start']+91 for a in events)]


def audit(folder,result):
    owner=folder.parents[1].name
    gate=result['mechanism_gate']
    require(result['status']=='ERROR' and result['scores'] is None and
            len(gate['findings'])==len(CASES[owner]),'not reviewed')
    failures=[]
    for case,portal,step,end in CASES[owner]:
        pair=folder.name+'/'+case
        require(gate['findings'][pair]==['navigation_or_collision_violation'],'other incident')
        path,=[p.parent for p in folder.glob('attempts/*/launch.json') if read(p)['kind']==pair]
        m=read(path/'case_evidence.json')['metrics']
        require(not any(m[k] for k in ['stall_s','oscillation_s','navigation_warnings','overlong_boss_step_frames'])
                and not any(m['wall_interior_frames'].values()),'compound failure')
        v,=m['door_violations']
        ep=read(path/'result.json')
        ev=ep['events']
        require(v['actor']=='player' and v['step']==step and v['kind']=='through' and v['portal']==portal
                and max(x['step'] for x in ev if x['kind']=='squeeze_end' and x['data']['id']==portal
                        and x['step']<step)==end and step-end>91
                and portal not in ep['frames'][step-1]['opened'],'unexpected gate state')
        track=[x['p'] for x in ep['frames'][step-3:step+1]]
        failures.append(dict(case=case,episode=engine.sha(path/'result.json'),violation=v,end=end,
                        track=track,steps_m=[dist(a,b) for a,b in zip(track,track[1:])],overlaps=exposure(ev)))
    return dict(schema='phase81-crossing-rejection/1',certificate=engine.sha(folder/'result_certificate.json'),
                layout=folder.name,gate=digest(gate),flags=failures)


def reviewed(base,key,result):
    folder=base/'layouts'/key
    owner=base.name
    if owner in CASES:
        receipt=audit(folder,result)
        require(receipt==read(OUT/'review02.json')['rejections'][owner],'unreviewed crossing')
        return dict(status='MECHANISM_INVALID',scores=None,Q=None,review=receipt)
    verdict=checked(base,key,result)
    if result['mechanism_gate']['passed']:
        for path in folder.glob('attempts/*/result.json'):
            with path.open('rb') as f:
                import json
                raw=f.read(400000).split(b'"events":',1)[1].split(b',"frames":',1)[0]
            require(not exposure(json.loads(raw)),'overlapping through windows: audit '+str(path))
    return verdict


engine.adjudicate=reviewed


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['review','resume'])
    args=parser.parse_args()
    with engine.writer_lock(OUT):
        require(engine.sha(OUT/'registration.json')==REG and read(OUT/'review01.json')['code']==engine.sha(
                  engine.ROOT/'full_pcg/phase81_review.py'),'review chain differs')
        signature={n:engine.sha(OUT/n) for n in ['review01.json','run02.err','door_screen_g4.json']}
        signature.update({n:engine.sha(engine.ROOT/'full_pcg'/n) for n in ['phase81_resume.py','phase81_doors.py']})
        if args.action=='review':
            receipts={}
            for owner in CASES:
                folder,=(OUT/'e'/owner/'layouts').iterdir()
                receipts[owner]=audit(folder,certified(folder,read(folder/'evaluation_protocol.json')))
            engine.lockfile(OUT/'review02.json',dict(signature=signature,rejections=receipts))
            print('Two specific rejections verified.')
        else:
            require(read(OUT/'review02.json')['signature']==signature,'amendment differs')
            engine.run(read(engine.CONFIG),OUT)


if __name__=='__main__':
    main()
