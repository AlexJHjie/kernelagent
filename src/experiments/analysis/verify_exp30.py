"""Recompute provenance for all curated changes against the frozen 40 cases.

Run from the project root. --write builds both CSV files after all checks
succeed. The default mode verifies the existing files without updating them.
No prompts or repair runs consume this analysis.
"""
import argparse
import csv
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .four_way import read, selections
from .verify_history import fingerprint, git


def graph_dir():
    graph = Path('work/exp30/graph.git')
    base = Path('work/cache/linux.git')
    alternate = graph / 'objects/info/alternates'
    if alternate.exists() and str((base / 'objects').resolve()) in alternate.read_text().splitlines():
        return graph
    return base


def version(rev):
    if not re.fullmatch('[a-f0-9]{40}', rev):
        raise ValueError('expected full commit SHA')
    makefile = git('show', f'{rev}:Makefile').decode(errors='replace')
    fields = dict(re.findall(r'^(VERSION|PATCHLEVEL|SUBLEVEL|EXTRAVERSION)[ \t]*=[ \t]*(.*)$', makefile, re.M))
    return '{VERSION}.{PATCHLEVEL}.{SUBLEVEL}{EXTRAVERSION}'.format(**fields).strip()


def title_key(title):
    # Strip release tags and patch series numbering sometimes added on backports.
    return ' '.join(re.sub(r'^(?:\[[^\]]+\]\s*)+', '', title.strip()).casefold().split())


def carries(message, sha):
    # Fixes: trailers can point to a shared ancestor for independent repairs.
    # Look for actual origin annotations, including "commit xxx upstream".
    return any(sha[:12] in line.lower() and re.search(
        r'(?i)\b(?:cherry[- ]?pick(?:ed)?|upstream|backport(?:ed)?|ported from)\b', line)
               for line in message.splitlines())


def screen(sha, source, fixes):
    _, title, body, pid = source
    for fix, (_, subject, message, official) in fixes.items():
        if (sha == fix or title_key(title) == title_key(subject) or pid == official
                or fix[:12] in body.lower() or carries(message, sha)):
            raise ValueError(f'possible related official fix: {sha} / {fix}')


def ancestor(repo, sha, target):
    result = subprocess.run(['git', '--git-dir=' + str(repo), 'merge-base', '--is-ancestor', sha, target])
    if result.returncode not in (0, 1):
        raise ValueError(f'cannot determine ancestry {sha} / {target}')
    return int(sha != target and result.returncode == 0)


def source_row(change, repo, targets, official):
    sha = change.commit
    source = fingerprint(sha)
    screen(sha, source, official)
    date, title, _, pid = source
    tree = version(sha)
    paths = git('show', '--name-only', '--format=', '--no-renames', sha).decode().splitlines()
    short = re.sub(r'^(\d+\.\d+)\.0\b', r'\1', tree)
    if change.path not in paths or change.version not in (tree, short):
        raise ValueError(f'path or version mismatch for {sha}, expected {tree} and one of {paths}')
    flags = [ancestor(repo, sha, target) for target in targets]
    return [sha, date, tree, title, pid, *flags]


def inventory(folder, changes, jobs):
    plan = read(folder / 'manifest.json')
    selections(plan)
    if set(read(Path('analysis/route1/manifest.json'))['round2']) != set(plan['regression']):
        raise ValueError('regression differs from round2')
    cases = {}
    for key in plan['new30'] + plan['regression']:
        path = Path('experiments/batch/cases') / key
        task, result = read(path / 'input.json'), read(path / 'result.json')
        if not task['case_id'] == result['case_id'] == key or task['target_commit'] != result['target_commit']:
            raise ValueError(f'inconsistent baseline target for {key}')
        cases[key] = task['target_commit']
    targets = list(dict.fromkeys(cases.values()))
    dataset = list(Path('KBenchSYZ').glob('*.json'))
    fixes = sorted({f['hash'] for path in dataset for f in read(path)['fix-commits']})
    if len(dataset) != 279 or len(fixes) != 269 or not set(cases) <= {p.stem for p in dataset}:
        raise ValueError('expected the complete 279-case archive and 269 official fixes')
    if not changes or len({c.commit for c in changes}) != len(changes):
        raise ValueError('empty or duplicate change list')
    repo = graph_dir()
    with ThreadPoolExecutor(jobs) as pool:
        versions = dict(zip(targets, pool.map(version, targets)))
        official = dict(zip(fixes, pool.map(fingerprint, fixes)))
        sources = list(pool.map(lambda c: source_row(c, repo, targets, official), changes))
    if len({r[4] for r in sources}) != len(sources):
        raise ValueError('duplicate stable patch ID')
    return {
        'provenance_targets.csv': [['case_id', 'group', 'target_commit', 'tree_version'],
                                   *[[key, 'new30' if key in plan['new30'] else 'regression', target, versions[target]]
                                     for key, target in cases.items()]],
        'provenance.csv': [['origin', 'date', 'tree_version', 'subject', 'stable_patch_id', *targets], *sources]}


def compare(path, rows, write):
    if write:
        tmp = path.with_suffix('.tmp')
        with tmp.open('w', newline='', encoding='utf8') as stream:
            csv.writer(stream, lineterminator='\n').writerows(rows)
        tmp.replace(path)
    with path.open(encoding='utf8', newline='') as stream:
        if list(csv.reader(stream)) != [list(map(str, row)) for row in rows]:
            raise ValueError(f'provenance mismatch in {path}')


def verify(folder, write=False, jobs=4):
    from agent.composition import CHANGES
    tables = inventory(folder, CHANGES, jobs)
    for name, rows in tables.items():
        compare(folder / name, rows, write)
    matrix = tables['provenance.csv']
    print(f'Checked {len(CHANGES)} precedents against 269 distinct official fixes. '
          f'40 cases, {len(matrix[0])-5} unique targets, '
          f'{sum(sum(row[5:]) for row in matrix[1:])} strict ancestor pairs.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--write', action='store_true')
    parser.add_argument('--jobs', type=int, choices=range(1, 9), default=4)
    args = parser.parse_args()
    verify(args.folder, args.write, args.jobs)
