"""Check the exp30 saved run index, audit receipts, historical snapshots and local links."""
import hashlib
import re
import tarfile
from collections import Counter
from pathlib import Path

from .. import legacy

ROOT = Path('analysis/route1/exp30')


def check(condition, message):
    if not condition:
        raise ValueError(message)


def read_rows(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        yield from legacy.rows(stream)


def check_runs():
    # The same run can be in both the pilot table and the full-group table.
    receipts = {}
    for path in sorted(ROOT.rglob('audit.csv')):
        for row in read_rows(path):
            if row['status'] == 'missing':
                continue
            row.pop('phase')
            key = row['run'], row['case_id']
            check(receipts.setdefault(key, row) == row, f'conflicting audit rows for {key}')
    runs = {(p.parents[2].name, p.parent.name)
            for p in Path('experiments').glob('r1_e30_*/cases/*/result.json')}
    check(len(runs) == 298 and runs == receipts.keys(), 'audit coverage differs from actual runs')
    status = Counter()
    for cost in read_rows(ROOT / 'costs.csv'):
        key = cost['run'], cost['case_id']
        entry = receipts.pop(key)
        scored = entry['status'] == 'ok'
        check(int(cost['scored']) == scored and int(cost['generation_failed']) ==
              (entry['status'] == 'generation_failed'), f'cost status mismatch for {key}')
        run = Path('experiments') / key[0] / 'cases' / key[1]
        check(Path(cost['result_path']) == run / 'result.json', f'wrong result path for {key}')
        if scored:
            for name, column in [('candidate.patch', 'patch_sha256'),
                                 ('review-000001.json', 'review_sha256')]:
                check(hashlib.sha256((run / name).read_bytes()).hexdigest() == entry[column],
                      f'changed {name} for {key}')
        status[cost['phase'], entry['status']] += 1
    check(not receipts and status == {('Final', 'ok'): 130, ('Development', 'ok'): 166,
                                    ('Development', 'generation_failed'): 2}, 'unexpected run totals')
    return dict(status)


def check_freezes():
    count = 0
    for version in range(1, 6):
        folder = ROOT / f'v{version}'
        with tarfile.open(folder / 'code.tar.gz') as archive:
            for line in (folder / 'frozen.sha256').read_text().splitlines():
                digest, name = line.split('  ', 1)
                check(hashlib.sha256(archive.extractfile(name).read()).hexdigest() == digest,
                      f'changed v{version} archive entry {name}')
                count += 1
    check(count == 275, 'unexpected number of frozen entries')
    return count


def check_links():
    counts = Counter()
    for doc in ROOT.rglob('*.md'):
        for link in re.findall(r'\]\(([^)]+)\)', doc.read_text()):
            if link.startswith(('https://', 'http://', '#')):
                continue
            check((doc.parent / link.partition('#')[0]).exists(), f'broken link in {doc}: {link}')
            counts['markdown'] += 1
    for path in ROOT.rglob('*.csv'):
        for row in read_rows(path):
            for field, raw in row.items():
                if not raw:
                    continue
                if field == 'trace':
                    base = ROOT if path.name == 'decisions.csv' else path.parent
                    check((base / raw).is_file(), f'broken trace in {path}: {raw}')
                    counts['trace'] += 1
                elif field.endswith(('_path', '_paths')):
                    for filename in raw.split():
                        check(Path(filename).is_file(), f'broken record in {path}: {filename}')
                        counts['records'] += 1
    return dict(counts)


if __name__ == '__main__':
    print('Runs', check_runs())
    print('Frozen files', check_freezes())
    print('Local links', check_links())
