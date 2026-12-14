"""Recheck individual certificates for the same-family frame-92 recovery incident."""
from math import dist
import argparse
from .phase81_resume import engine,OUT,REG,checked,reviewed,exposure
from .phase73_integrity import certified
from .common import read,digest
from combat_pcg.contracts import require


def expiry(base,key,result):
    path=base/'layouts'/key
    if result['mechanism_gate']['passed'] or base.name in ['7212027-B-4-00','7212027-B-4-07']:
        return reviewed(base,key,result)
    gate=result['mechanism_gate']
    proofs=[]
    for case,findings in gate['findings'].items():
        if findings!=['navigation_or_collision_violation']:
            return checked(base,key,result)
        run,=[p.parent for p in path.glob('attempts/*/launch.json') if read(p)['kind']==case]
        m=read(run/'case_evidence.json')['metrics']
        if not m['door_violations']:
            return checked(base,key,result)
        layout=read(path/'packages'/f'{key}.json')['layout']
        require(result['status']=='ERROR' and result['scores'] is None and layout['seed']==1860723489
                and not any(m['wall_interior_frames'].values()) and not any(
                m[k] for k in ['stall_s','oscillation_s','navigation_warnings','overlong_boss_step_frames']),
                'compound or new family door failure')
        ep=read(run/'result.json')
        require(not exposure(ep['events']),'multiple simultaneous incidents')
        for v in m['door_violations']:
            step=v['step']
            gate_id=v['portal']
            sq=max((a['step'] for a in ep['events'] if a['kind']=='squeeze_end'
                    and a['data']['id']==gate_id and a['step']<step),default=-1)
            track=[f['p'] for f in ep['frames'][step-3:step+1]]
            lengths=[dist(x,y) for x,y in zip(track,track[1:])]
            require(v['actor']=='player' and v['kind']=='through' and sq>0 and step-sq==92
                    and gate_id not in ep['frames'][step-1]['opened']
                    and lengths[0]<=5/60+.00001 and lengths[1]>5/60+.00001
                    and gate['episode_hashes'][case]==engine.sha(run/'result.json'),
                    'unclassified door violation '+case)
            proofs.append(dict(case=case,violation=v,end=sq,track=track,steps_m=lengths,
                               episode=gate['episode_hashes'][case]))
    require(proofs,'empty incident')
    return dict(status='MECHANISM_INVALID',scores=None,Q=None,
                review=dict(schema='phase81-expiry-rejection/1',layout=key,gate=digest(gate),
                            certificate=engine.sha(path/'result_certificate.json'),flags=proofs))


engine.adjudicate=expiry


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('mode',choices=['review','resume'])
    args=parser.parse_args()
    with engine.writer_lock(OUT):
        require(engine.sha(OUT/'registration.json')==REG,'registration changed')
        audit=read(OUT/'review02.json')
        sig={n:engine.sha(OUT/n) for n in ['review02.json','run03.err']}
        sig.update({n:engine.sha(engine.ROOT/'full_pcg'/n) for n in [
                   'phase81_review.py','phase81_resume.py','phase81_doors.py','phase81_expiry.py']})
        require(all(sig[n]==audit['signature'][n] for n in ['phase81_resume.py','phase81_doors.py'])
                and read(OUT/'review01.json')['code']==sig['phase81_review.py']
                and engine.sha(OUT/'review01.json')==audit['signature']['review01.json'],'audit differs')
        if args.mode=='review':
            base=OUT/'e/7212027-B-6-04'
            folder,=(base/'layouts').iterdir()
            receipt=expiry(base,folder.name,certified(folder,read(folder/'evaluation_protocol.json')))
            engine.lockfile(OUT/'review03.json',dict(signature=sig,rejection=receipt))
        else:
            require(sig==read(OUT/'review03.json')['signature'],'amendment differs')
            engine.run(read(engine.CONFIG),OUT)


if __name__=='__main__':
    main()
