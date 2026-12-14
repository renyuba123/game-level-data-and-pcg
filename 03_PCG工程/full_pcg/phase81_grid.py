"""Match compound player/boss synchronization warnings against actual mesh edges."""
from collections import Counter
from .phase81_continue import OUT,engine,resume,quarantine,difference,certify
from .common import read,digest
from combat_pcg.contracts import require


def guard(base,key,result):
    folder=base/'layouts'/key
    gate=result['mechanism_gate']
    if gate['passed'] or not all(v==['navigation_warning'] for v in gate['findings'].values()):
        return quarantine(base,key,result)
    delta=difference(folder)
    if all(v[1]==2 for v in delta.values()):
        return quarantine(base,key,result)
    require(read(folder/'packages'/f'{key}.json')['layout']['seed']==1860723489 and
            result['status']=='ERROR' and not result['scores'] and len(gate['findings'])==12
            and all(v[0]==0 and v[1]>0 and v[2] for v in delta.values()),'unclassified geometry issue')
    expected=Counter(f"WARNING: Navigation region synchronization had {v[1]} edge error(s)." for v in delta.values())
    flags={}
    for path in folder.glob('attempts/*/case_evidence.json'):
        case=read(path)
        m=case['metrics']
        require(Counter(m['navigation_warnings'])==expected and
                not any(m[k] for k in ['stall_s','oscillation_s','door_violations','overlong_boss_step_frames'])
                and not any(m['wall_interior_frames'].values()),'compound failure')
        flags[case['case']]=dict(episode=case['sha256'],raster=delta)
    require(flags.keys()==gate['findings'].keys(),'partial warning evidence')
    return dict(status='MECHANISM_INVALID',scores=None,Q=None,review=dict(schema='phase81-grid-rejection/2',
                layout=key,flags=flags,gate=digest(gate),certificate=engine.sha(folder/'result_certificate.json')))


engine.adjudicate=guard


if __name__=='__main__':
    certify()
    engine.lockfile(OUT/'review07.json',dict(previous=engine.sha(OUT/'review06.json'),
                    code=engine.sha(engine.ROOT/'full_pcg/phase81_grid.py'),error=engine.sha(OUT/'run08.err')))
    resume()
