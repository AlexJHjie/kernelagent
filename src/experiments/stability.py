"""Three independent fresh reviews per patch, isolated from ordinary runs and cache."""
import argparse
import json
import shutil
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from dotenv import load_dotenv

from agent.config import model_config
from .legacy import normalize
from .review_cache import complete, freeze, inputs, key_for, sha
from .runner import Files, identifier, progress, review

BANDS = [(1,4,1), (4,7,2), (7,8.6,1), (8.6,9,2), (9,9.4,2), (9.4,11,2)]
ROUNDS = 3


def sample(source, snapshot, seed):
    pool = []
    for folder in sorted((source/'cases').iterdir()):
        attempts = sorted(folder.glob('review-*.json'))
        if not attempts:
            continue
        old = normalize(json.loads(attempts[-1].read_text()))
        if not complete(old):
            continue
        case, links, patch = inputs(folder)
        if case['patch_sha256'] != old['patch_sha256']:
            raise ValueError(f"review input changed: {folder.name}")
        pool.append(dict(case_id=folder.name, original=old['average'],
                         key=key_for(snapshot,case,links,patch)))
    pool.sort(key=lambda row: sha(f"review-stability:{seed}:{row['case_id']}"))
    selected = []
    for lo, hi, count in BANDS:
        group = [row for row in pool if lo <= row['original'] < hi]
        if len(group) < count:
            raise ValueError(f"insufficient candidates in band {lo}–{hi}")
        for row in group[:count]:
            selected.append(dict(row, band=f'[{lo},{hi})' if hi <= 10 else f'[{lo},10]'))
    return selected


def run(args):
    load_dotenv('.env')
    cfg = tomllib.loads(args.config.read_text())
    cfg['reviewer'] = model_config(cfg['reviewer'])
    snapshot = freeze(cfg)
    if not snapshot['expected']:
        raise ValueError('stability requires locked reviewer')
    cfg['_review_snapshot'] = snapshot
    source = Path(cfg['output'])/args.source
    root = Path(cfg['output'])/'.stability'/args.name
    root.mkdir(parents=True,exist_ok=True)
    manifest = root/'manifest.json'
    if manifest.exists():
        data = json.loads(manifest.read_text())
        if (data['source'],data['seed'],data['snapshot'],data['threshold']) != (
                args.source,args.seed,snapshot,cfg['threshold']):
            raise ValueError("changed settings; choose a new study name")
    else:
        data = dict(source=args.source,seed=args.seed,snapshot=snapshot,threshold=cfg['threshold'],
                    cases=sample(source,snapshot,args.seed))
        Files(root,cfg).save(manifest.name,data)

    def task(item):
        n, row = item
        case_id = identifier(row['case_id'])
        original = source/'cases'/case_id
        folder = root/f'round-{n}'/case_id
        folder.mkdir(parents=True,exist_ok=True)
        for name in ['result.json','candidate.patch','upstream.json']:
            if not (folder/name).exists():
                shutil.copyfile(original/name,folder/name)
        if key_for(snapshot,*inputs(folder)) != row['key']:
            raise ValueError(f'input drift: {case_id}')
        path = folder/'review-000001.json'
        if not path.exists():
            progress(f"Round {n}/{ROUNDS} · {case_id[:8]}")
            review(Files(folder,cfg),cfg,fresh=True)
        result = json.loads(path.read_text())
        if not result.get('cache_bypass') or result['cache_key'] != row['key'] or result['cache_hit']:
            raise ValueError(f'not an independent review: {path}')

    jobs = [(n,row) for n in range(1,ROUNDS+1) for row in data['cases']]
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        list(pool.map(task,jobs))
    return root


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('name',type=identifier)
    parser.add_argument('--source',type=identifier,default='batch')
    parser.add_argument('--config',type=Path,default=Path('configs/h0.toml'))
    parser.add_argument('--seed',type=int,default=20261215)
    parser.add_argument('--jobs',type=int,choices=range(1,5),default=4)
    args = parser.parse_args()
    print(run(args))
