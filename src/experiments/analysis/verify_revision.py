"""Check a completed paired trial against the frozen local Git and P0 archives."""
import argparse
import csv
import json
import os
import subprocess
import tempfile
import tomllib
from pathlib import Path

from .. import legacy
from ..review_cache import complete, effective, inputs, sha
from .paired_revision import read, selections


def check_run(run, base, snapshot, system, common, git):
    result, links, patch = inputs(run)
    baseline = read(base/'result.json')
    ref = result['refinement']
    usage = result['usage']
    receipt = sorted(run.glob('review-*.json'))[-1]
    review = legacy.normalize(read(receipt))
    key = legacy.archived_key(snapshot, result, links, patch)
    git('apply', '--cached', '--check', '-', data=patch.encode())
    original = read(base/'input.json')
    if (result['target_commit'] != baseline['target_commit']
            or read(run/'input.json') != original or links != read(base/'upstream.json')
            or not set(result['files']) <= set(baseline['files'])
            or ref['input_sha256'] != baseline['patch_sha256']):
        raise ValueError(f'input or edit scope mismatch: {run}')
    if (not complete(review) or key != review['cache_key'] or review['cache_bypass']
            or review['patch_sha256'] != result['patch_sha256']
            or review['prompt_sha256'] != snapshot['profile']['prompt_sha256']
            or legacy.archived_cache(run.parents[2]/'.review_cache'/(key+'.json'))['scores'] != review['scores']
            or (not review['cache_hit'] and effective(review['raw']) != snapshot['expected'])):
        raise ValueError(f'P0 mismatch: {run}')
    if (not result['turns'] == usage['requests'] == usage['responses'] == 2
            or (result['model'], result['reasoning_effort'], result['prompt_sha256']) != system):
        raise ValueError(f'generation budget or model mismatch: {run}')
    with (run/'trajectory.jsonl').open() as stream:
        evidence = next(r['data']['content'] for r in map(json.loads, stream) if r['event'] == 'draft_evidence')
    if sha(evidence) != ref['evidence_sha256'] or not evidence.startswith(common):
        raise ValueError(f'common source context mismatch: {run}')
    return evidence, dict(run=run.parents[1].name, case_id=run.name, commit=result['target_commit'],
                          patch_sha256=result['patch_sha256'], review_key=key, review_sha256=sha(receipt.read_text()),
                          apply_check=True, edit_scope=True, p0=True, same_context=True)


def verify(folder):
    cfg = tomllib.loads(Path('configs/plain_revision.toml').read_text())
    lock = read(legacy.archived_lock(Path('.')))
    snapshot = dict(profile=lock['request_profile'], expected=lock['response'])
    plan = read(folder/'manifest.json')
    root = Path(cfg['output'])
    agent = read(root/plan['a1']/'config.json')['agent']
    system = agent['model'], agent['reasoning_effort'], sha((root/plan['a1']/'system.txt').read_text())
    checked = {}
    with tempfile.TemporaryDirectory() as tmp:
        def git(*args, data=None):
            subprocess.run(['git', '--git-dir=' + cfg['repository'], *args], input=data, check=True,
                           env=dict(os.environ, GIT_INDEX_FILE=tmp+'/index'))
        for _, key, runs in selections(plan):
            base = root/runs['H0']/'cases'/key
            git('read-tree', read(base/'result.json')['target_commit'])
            common = ''
            for arm in ('A', 'C'):
                run = root/runs[arm]/'cases'/key
                data, row = check_run(run, base, snapshot, system, common, git)
                if arm == 'A':
                    common = data
                checked[run] = row
    with (folder/'audit.csv').open('w') as stream:
        writer = csv.DictWriter(stream, fieldnames=next(iter(checked.values())).keys(), lineterminator='\n')
        writer.writeheader()
        writer.writerows(checked.values())
    print(f'Checked {len(checked)} revision runs against their original Git index and P0 cache.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    verify(parser.parse_args().folder)
