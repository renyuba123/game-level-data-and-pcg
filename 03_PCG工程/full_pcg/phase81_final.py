"""Resume after a second-family through incident. Original Nav4 verdicts remain binding."""
from .phase81_manual import engine,resolve,OUT,certify,resume
from .phase81_resume import exposure
from .common import read,digest
from combat_pcg.contracts import require


def decide(base,key,result):
    if key!='094ad0a3dd7f394bb076512df6a0831beaa27546a9ea3aa76390fd05c3d2a8a0':
        return resolve(base,key,result)
    folder=base/'layouts'/key
    gate=result['mechanism_gate']
    case=key+'/supply_2'
    require(not gate['passed'] and gate['findings']=={case:['navigation_or_collision_violation']}
            and result['scores'] is None and result['status']=='ERROR','changed failure')
    path,=[p.parent for p in folder.glob('attempts/*/launch.json') if read(p)['kind']==case]
    metrics=read(path/'case_evidence.json')['metrics']
    v,=metrics['door_violations']
    ep=read(path/'result.json')
    windows=exposure(ep['events'])
    require(gate['episode_hashes'][case]==engine.sha(path/'result.json') and v['step']==2715
            and v['kind']=='through' and v['actor']=='player' and
            any(x['first']==v['portal'] and x['start']==2509 and x['replaced']==2589 for x in windows)
            and not any(metrics['wall_interior_frames'].values()) and not any(metrics[k] for k in
            ['stall_s','oscillation_s','navigation_warnings','overlong_boss_step_frames']),'unexpected incident')
    return dict(status='MECHANISM_INVALID',scores=None,Q=None,review=dict(schema='phase81-overwrite-rejection/2',
               layout=key,gate=digest(gate),certificate=engine.sha(folder/'result_certificate.json'),
               flags=[dict(case=case,violation=v,episode=gate['episode_hashes'][case],windows=windows)]))


engine.adjudicate=decide


if __name__=='__main__':
    certify()
    engine.lockfile(OUT/'review08.json',dict(previous=engine.sha(OUT/'review07.json'),
             errors=[engine.sha(OUT/f'run{n:02}.err') for n in range(9,13)],
             code={n:engine.sha(engine.ROOT/'full_pcg'/n) for n in ['phase81_manual.py','phase81_final.py']}))
    resume()
