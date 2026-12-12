"""Read-only, independent Nav4 movement screen and receipt audit."""
from math import dist
from collections import Counter
from .common import read, write
from .phase73_run import OUT, MultiscaleArchive
from .multiscale_audit import sha
from combat_pcg.contracts import require


def scan(path, expected):
    require(sha(path) == expected, f'episode changed: {path}')
    ep = read(path)
    frames = ep['frames']
    boss = ep['events'][0]['data']['boss']
    player = ep['events'][0]['data']['player']
    limit = ep['combat']['boss']['speed_mps'] / ep['physics_hz'] + .015
    radius = sum(ep['combat'][x]['radius_m'] for x in ('boss','player'))
    flags = []
    stops = 0
    for i, f in enumerate(frames):
        nav = ep['navigation'][i]
        step = dist(boss, f['b'])
        stops += nav['selection']['reason'] == 'player_contact_stop'
        if step > limit:
            vec = [x-y for x,y in zip(f['b'],boss)]
            offset = [x-y for x,y in zip(boss,player)]
            cosine = sum(a*b for a,b in zip(vec,offset))/(step*dist(player,boss))
            flags.append(dict(step=i+1, motion=step, limit=limit, radial_cos=cosine,
                              overlap=radius-dist(player,boss), gap_after=dist(f['p'],f['b']),
                              active_target_delta=dist(nav['selected'],boss), nav=nav,
                              result=ep['result'], end_step=len(frames)))
        player, boss = f['p'], f['b']
    return dict(layout=ep['layout_hash'], case=ep['case_id'], frames=len(frames),
                contacts=stops, flags=flags, sha256=expected)


def audit():
    items = {}
    archive = MultiscaleArchive()
    for path, _, expected, _ in archive.battle_index().values():
        items[expected] = (path, 'history')
    tree = archive.history.with_name('phase68_nav4_single_tree_v1')
    for receipt in tree.glob('attempts/*/case_evidence.json'):
        items[read(receipt)['sha256']] = (receipt.with_name('result.json'), 'tree')
    for folder in sorted((OUT/'layouts').iterdir()):
        cert = read(folder/'result_certificate.json')
        require(sha(folder/'evaluation_protocol.json') == cert['protocol_sha256'], 'protocol differs')
        for name, expected in cert['files'].items():
            path = folder/name
            if name.startswith('attempts/'):
                items[expected] = path, 'phase73'
            else:
                require(sha(path) == expected, 'corrupt '+name)
    rows = [scan(path, h) | {'scope':scope} for h,(path,scope) in items.items()]
    result = dict(episodes=len(rows), scope=dict(Counter(r['scope'] for r in rows)),
                  frames=sum(r['frames'] for r in rows), contacts=sum(r['contacts'] for r in rows),
                  violations=sum(len(r['flags']) for r in rows))
    print(result, flush=True)
    write(OUT/'diagnosis'/f"screen_{len(rows)}.json", result | {'episodes_detail':rows})


if __name__ == '__main__':
    audit()
