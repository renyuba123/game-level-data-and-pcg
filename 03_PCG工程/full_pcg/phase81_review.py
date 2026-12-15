"""Additive rejection receipts only. The frozen gate still applies to every other certificate."""
import argparse
from . import phase81 as engine
from .phase81_gate import adjudicate as frozen
from .phase73_integrity import certified
from .common import read,digest
from combat_pcg.contracts import require
from learning_pcg.pcgrl.v2.navigation_diff import region_edges

OUT=engine.output(read(engine.CONFIG))
REG='1a3d2eec9a2e9a5c6035f352feddab06013689c91572c5d727bdb547e6c2c432'
TARGET='db9295afa339227d2703143d6effeb70b87da972cb64e645de9039049bb0f408'
OWNER='7212027-B-3-07'


def difference(folder):
    packet=read(folder/'packages'/f'{folder.name}.json')
    result={}
    for role,tris in packet['navigation'].items():
        factor=.01 if role=='boss' else .1
        original,extra=region_edges(tris,1.5)
        raster,discarded=region_edges(tris,1.5,factor)
        if extra or discarded or original!=raster:
            result[role]=[extra,discarded,sorted(map(list,original-raster)),sorted(map(list,raster-original))]
    return result


def inspect(folder,result):
    require(folder.name==TARGET and folder.parents[1].name==OWNER and
            result['status']=='ERROR' and result['scores'] is None,'not the reviewed rejection')
    gate=result['mechanism_gate']
    require(not gate['passed'] and len(gate['findings'])==12 and
            all(v==['navigation_warning'] for v in gate['findings'].values()),'unexpected failure')
    delta=difference(folder)
    require(delta==dict(player=[0,2,[[112,115]],[]]),'unexpected raster discrepancy')
    proofs={}
    for path in sorted(folder.glob('attempts/*/case_evidence.json')):
        record=read(path)
        m=record['metrics']
        require(record['sha256']==gate['episode_hashes'][record['case']] and
                m['navigation_warnings']==['WARNING: Navigation region synchronization had 2 edge error(s).']
                and not any(m['wall_interior_frames'].values()) and
                not any(m[k] for k in ['stall_s','oscillation_s','door_violations','overlong_boss_step_frames']),
                'new anomaly')
        proofs[record['case']]=[engine.sha(path),engine.sha(path.with_name('godot.log'))]
    require(len(proofs)==12,'missing evidence')
    return dict(schema='phase81-specific-rejection/1',registration=REG,layout=TARGET,owner=OWNER,
                certificate=engine.sha(folder/'result_certificate.json'),gate=digest(gate),
                discrepancy=delta,case_proofs=proofs)


def checked(base,key,result):
    if key!=TARGET:
        return frozen(base,key,result)
    audit=inspect(base/'layouts'/key,result)
    require(audit==read(OUT/'review01.json')['rejection'],'specific receipt mismatch')
    return dict(status='MECHANISM_INVALID',scores=None,Q=None,review=audit)


engine.adjudicate=checked


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('mode',choices=['review','resume'])
    args=parser.parse_args()
    with engine.writer_lock(OUT):
        require(engine.sha(OUT/'registration.json')==REG,'registration changed')
        code=engine.sha(engine.ROOT/'full_pcg/phase81_review.py')
        if args.mode=='review':
            folder=OUT/'e'/OWNER/'layouts'/TARGET
            controls={p.name:difference(p) for p in sorted(OUT.glob('e/*/layouts/*')) if p.name!=TARGET}
            require(len(controls)==22 and not any(controls.values()),'unresolved spread')
            result=certified(folder,read(folder/'evaluation_protocol.json'))
            engine.lockfile(OUT/'review01.json',dict(code=code,controls=controls,
                        rejection=inspect(folder,result),error=engine.sha(OUT/'run01.err')))
            print('Certified exclusion. 22 controls, 12 warnings, no engine starts.')
        else:
            require(read(OUT/'review01.json')['code']==code,'review implementation differs')
            engine.run(read(engine.CONFIG),OUT)


if __name__=='__main__':
    main()
