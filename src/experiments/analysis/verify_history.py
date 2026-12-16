"""Verify the offline history inventory against the local Git archive.

The generator does not read this inventory or the official fixes.
"""
import argparse
import csv
import json
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from agent.precedents import CHANGES


def git(*args, data=None):
    return subprocess.check_output(['git', '--git-dir=work/cache/linux.git', *args], input=data)


def fingerprint(rev):
    if not re.fullmatch('[a-f0-9]{40}', rev):
        raise ValueError('expected full commit SHA')
    log = git('show', '-s', '--format=%cs%n%s%n%b', rev).decode(errors='replace')
    date, subject, body = log.split('\n', 2)
    patch = git('show', '--format=', '--no-renames', rev)
    pid = git('patch-id', '--stable', data=patch).decode().split()[0]
    return date, subject, body, pid


def check(history, sources, fixes, targets, ancestry):
    sha = history['origin']
    date, title, body, pid = fingerprint(sha)
    if (date, title, pid) != (history['date'], history['subject'], history['stable_patch_id']):
        raise ValueError(f'inconsistent provenance for {sha}')
    for fix, (_, subject, message, official) in fixes.items():
        if (sha == fix or title == subject or pid == official or fix[:12] in body
                or re.search(r'(?i)(cherry.picked|upstream commit|backport).*' + sha[:12], message)):
            raise ValueError(f'possible related fix: {sha} / {fix}')
    if sha in sources:
        entry = sources[sha]
        edited = git('show', '--name-only', '--format=', sha).decode().splitlines()
        if entry.path not in edited or entry.version != re.sub(r'^(\d+\.\d+)\.0\b', r'\1', history['tree_version']):
            raise ValueError(f'path or version mismatch for {sha}')
    if ancestry:
        for target in targets:
            result = subprocess.run(['git', '--git-dir=work/cache/linux.git',
                                     'merge-base', '--is-ancestor', sha, target])
            if (result.returncode not in (0, 1) or
                    (sha != target and result.returncode == 0) != (history[target] == '1')):
                raise ValueError(f'ancestry mismatch: {sha} / {target}')


def verify(folder, ancestry):
    with (folder/'provenance.csv').open(encoding='utf8') as stream:
        inventory = list(csv.DictReader(stream))
    sources = {item.commit: item for item in CHANGES}
    if (len(sources) != len(CHANGES) or not sources.keys() <= {r['origin'] for r in inventory}
            or len(set(r['stable_patch_id'] for r in inventory)) != len(inventory)):
        raise ValueError('duplicate change or missing provenance')
    ids = json.loads((folder/'manifest.json').read_text())['round2']
    targets = [json.loads((Path('experiments/batch/cases')/i/'input.json').read_text())['target_commit']
               for i in ids]
    fixes = {fix['hash'] for p in Path('KBenchSYZ').glob('*.json')
             for fix in json.loads(p.read_text())['fix-commits']}
    if not fixes or not inventory or not targets:
        raise ValueError('incomplete archive')
    with ThreadPoolExecutor(3) as pool:
        official = dict(zip(sorted(fixes), pool.map(fingerprint, sorted(fixes))))
        list(pool.map(lambda row: check(row, sources, official, targets, ancestry), inventory))
    print(f'Checked {len(sources)} active and {len(inventory)-len(sources)} other precedents '
          f'against {len(fixes)} distinct fixes. Rechecked ancestry: {ancestry}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--ancestry', action='store_true', help='repeat all merge-base checks')
    args = parser.parse_args()
    verify(args.folder, args.ancestry)
