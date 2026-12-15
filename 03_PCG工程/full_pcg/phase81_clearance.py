"""Non-scoring audit of overlapping squeeze timers for otherwise certified episodes."""
from math import dist
import json
from shapely.geometry import LineString
from . import phase81_expiry as incident
from .phase81_resume import engine,OUT,REG,exposure,checked
from .common import read,digest
from combat_pcg.contracts import require


def distances(folder):
    rows=[]
    for path in sorted(folder.glob('attempts/*/result.json')):
        with path.open('rb') as stream:
            events=json.loads(stream.read(400000).split(b'"events":',1)[1].split(b',"frames":',1)[0])
        for risk in exposure(events):
            ep=read(path)
            layout=read(folder/'packages'/f'{folder.name}.json')['layout']
            door=next(p for p in layout['portals'] if p['id']==risk['first'])
            start=risk['start']+92
            stop=min([x['step'] for x in events if x['kind'] in ('portal_open','squeeze_end')
                      and x['data'].get('id')==door['id'] and x['step']>=risk['replaced']]+[len(ep['frames'])])
            if start>stop:
                continue
            track=LineString([f['p'] for f in ep['frames'][start-2:stop]])
            line=LineString([[x*ep['layout_scale'] for x in pt] for pt in door['segment']])
            rows.append(risk|dict(episode=engine.sha(path),case=ep['case_id'],start_frame=start,
                         stop_frame=stop,distance=track.distance(line)))
    return rows


def screen(base,key,result):
    if not result['mechanism_gate']['passed']:
        return incident.expiry(base,key,result)
    verdict=checked(base,key,result)
    risks=distances(base/'layouts'/key)
    require(all(x['distance']>1.0 for x in risks),'unresolved player contact near prior door '+key)
    if risks:
        engine.lockfile(OUT/'clearances'/(key+'.json'),dict(layout=key,risks=risks))
    return verdict


engine.adjudicate=screen


def main():
    with engine.writer_lock(OUT):
        require(engine.sha(OUT/'registration.json')==REG,'registration changed')
        earlier=read(OUT/'review03.json')['signature']
        for name,value in earlier.items():
            require(engine.sha((engine.ROOT/'full_pcg' if name.endswith('.py') else OUT)/name)==value,
                    'incident evidence or implementation changed')
        folder,=(OUT/'e/7212027-B-8-03/layouts').iterdir()
        risk=distances(folder)
        require(len(risk)==1 and risk[0]['distance']>1,'unexpected clearance')
        engine.lockfile(OUT/'review04.json',dict(previous=engine.sha(OUT/'review03.json'),risk=risk,
                        implementation=engine.sha(engine.ROOT/'full_pcg/phase81_clearance.py'),
                        error=engine.sha(OUT/'run04.err')))
        engine.run(read(engine.CONFIG),OUT)


if __name__=='__main__':
    main()
