"""Fail closed on broken archives and distinguish adjudicated failures from system errors."""
from pathlib import Path
from .common import digest, read, write, ROOT
from .multiscale_audit import sha
from combat_pcg.contracts import require

ORIGINAL = '60479255a0b8d1577775eadafb43bc09be58c571d8c5bc417394da9188db53ea'


def registration_check(output, current):
    original = output/'registration.json'
    if not original.exists():
        require(not any(output.glob('*/generation_*.json')), 'missing registration')
        write(original, current)
        return
    prior = read(original)
    if prior == current:
        return
    amendment = read(output/'resume_protocol.json')
    require(sha(original) == ORIGINAL == amendment['base_sha256'], 'not the audited run')
    if (output/'recurrence_review.json').exists():
        extension = read(output/'recurrence_review.json')
        require(sha(output/'resume_protocol.json')==extension['previous_sha256'], 'first amendment differs')
        amendment['code'].update(extension['code'])
        amendment['anchors'].update(extension['anchors'])
        previous = output/'recurrence_review.json'
        for index, path in enumerate(sorted(output.glob('risk_review_*.json')), 3):
            review = read(path)
            require(path.name == f'risk_review_{index:02}.json' and
                    sha(previous) == review['previous_sha256'] and
                    review['code'].keys() <= {'phase73_integrity.py'}, 'broken review chain')
            amendment['code'].update(review['code'])
            for name, expected_hash in review['anchors'].items():
                require(sha(output/name) == expected_hash, 'risk evidence changed: '+name)
            previous = path
    expected = dict(prior['code'])
    expected.update(amendment['code'])
    require(set(amendment['code']) == {'phase73_run.py','phase73_nav4.py','phase73_engine.py',
                                       'phase73_integrity.py'}, 'unexpected code migration')
    require(prior | {'code':expected} == current, 'registered inputs or code changed')
    for file, checksum in amendment['anchors'].items():
        require(sha(output/file) == checksum, 'amendment evidence changed: '+file)


def budget(output, config):
    folders = list((output/'layouts').glob('*'))
    starts = list(output.glob('layouts/*/attempts/*/launch.json'))
    depth = list(output.glob('layouts/*/depthmap_attempts/*.json'))
    require(len(folders) + config['population'] <= config['max_independent_layouts']
            and len(starts) <= config['max_godot_episodes']
            and len(depth) <= config['max_depthmap_calls'], 'global budget exceeded')
    for folder in folders:
        for pattern in ('attempts/*/launch.json','depthmap_attempts/*.json'):
            files = sorted(folder.glob(pattern))
            require([read(p)['number'] for p in files] == list(range(1,len(files)+1)), 'receipt gap')
        require(len(list(folder.glob('depthmap_attempts/*.json'))) <= 10, 'space budget exceeded')
        require(len(list(folder.glob('attempts/*/launch.json'))) <= 24, 'launch budget exceeded')
    return {'layouts':len(folders), 'godot':len(starts), 'depthmap':len(depth)}


def certified(target, protocol):
    receipt = read(target/'result_certificate.json')
    require(receipt['protocol_sha256'] == sha(target/'evaluation_protocol.json'), 'protocol changed')
    key = target.name
    score = read(target/'result.json')
    required = {'result.json', f'packages/{key}.json', f'space/{key}/comparison.json',
                f'space/{key}/certificate.json'}
    required.update(f'space/{key}/{state}/{name}' for state in ['initial','all_open']
                    for name in ['complete.json','metrics.csv','section.dxf'])
    cases = {}
    for path in target.glob('attempts/*/launch.json'):
        launch = read(path)
        folder = path.parent
        require(launch['request_sha256'] == sha(folder/'request.json')
                and launch['godot_sha256'] == protocol['godot_sha256'], 'launch changed')
        ep = folder/'result.json'
        if ep.is_file():
            require(read(folder/'exit.json')['returncode'] == 0 and launch['kind'] not in cases,
                    'uncertified or duplicate battle')
            required.add(ep.relative_to(target).as_posix())
            cases[launch['kind']] = receipt['files'][ep.relative_to(target).as_posix()]
    gate = score['mechanism_gate']
    require(len(cases) == 12 and set(cases) == {p['id'] for p in protocol['pairs']}
            and cases == gate['episode_hashes'] and key == gate['layout'], 'battle receipts differ')
    if gate['passed']:
        required.update([f'scoring/{key}/score.json',f'scoring/{key}/summary.json'])
    require(required == set(receipt['files']) and
            all(sha(target/name)==value for name,value in receipt['files'].items()), 'cached evidence changed')
    return score


def decision(output, key, result):
    if result['status'] in ('COMPLETE_DRAFT','UNCERTAIN') and result['mechanism_gate']['passed']:
        return {k:result[k] for k in ('status','scores','Q')}
    record = read(output/'resume_protocol.json')
    only = record['quarantine']
    if only['layout'] != key and (output/'recurrence_review.json').exists():
        only = read(output/'recurrence_review.json')['quarantine']
        for path in sorted(output.glob('risk_review_*.json')):
            if only['layout'] == key:
                break
            only = read(path)['quarantine']
    gate = result['mechanism_gate']
    require(result['status']=='ERROR' and not gate['passed'] and key == gate['layout'] == only['layout']
            and result['scores'] is None and digest(gate) == only['gate_digest']
            and sha(output/'layouts'/key/'result_certificate.json') == only['certificate'],
            'unreviewed mechanism failure or recurrence; pause for system review')
    return dict(status='MECHANISM_INVALID', scores=None, Q=None, mechanism_gate=gate)

