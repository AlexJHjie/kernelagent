"""Count existing guard observations on archived drafts, without generation or scoring."""
import csv
import json
import os
import subprocess
import tempfile
import argparse
from collections import Counter
from pathlib import Path

from agent.guard_evidence import observations
from agent.refinement import digest, evidence


class Index:
    """Use a disposable Git index and object store, leaving the shared Linux tree read-only."""
    def __init__(self, root):
        self.root = root

    def git(self, *args, data=None):
        try:
            return subprocess.check_output(['git', *args], input=data, cwd=self.root,
                                           stderr=subprocess.PIPE, env=self.env).decode(errors='replace')
        except subprocess.CalledProcessError as e:
            raise ValueError(e.stderr.decode(errors='replace')) from e

    def diff(self, flags, paths, timeout):
        return dict(exit_code=0, truncated=False, stdout=self.git(
            'diff', '--cached', '--no-renames', '--no-ext-diff', '--no-textconv',
            *flags, self.target, '--', *paths))

    def context(self, case, patch):
        self.target = case['target_commit']
        self.git('read-tree', self.target)
        self.git('apply', '--cached', '--whitespace=nowarn', '-', data=patch.encode())
        if self.diff([], [], 60)['stdout'] != patch:
            raise ValueError('draft did not round-trip')
        return evidence(self, patch)


def scan(ws, folder):
    result = json.loads((folder/'result.json').read_text())
    if not result['generated']:
        return 'no_draft', ''
    patch = (folder/'candidate.patch').read_text()
    task = json.loads((folder/'input.json').read_text())
    if digest(patch) != result['patch_sha256'] or task['target_commit'] != result['target_commit']:
        raise ValueError('input mismatch')
    context = ws.context(result, patch)
    facts = observations(ws, context, task['crash_report'])
    return ','.join(sorted({obs.relation for obs in facts})) or 'none', digest(context)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, default=Path('analysis/route1/manifest.json'))
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    inventory = args.manifest.parent
    plan = json.loads(args.manifest.read_text())
    chosen = plan.get('new60', plan.get('round2', []))
    pilot = set(plan.get('pilot', []))
    output = args.out or inventory/'prep/coverage.csv'
    counts = Counter()
    with tempfile.TemporaryDirectory() as temp:
        subprocess.run(['git', 'init', '-q', '--template=', temp], check=True)
        ws = Index(temp)
        ws.env = dict(os.environ, GIT_ALTERNATE_OBJECT_DIRECTORIES=str(Path('work/cache/linux.git/objects').resolve()))
        rows = []
        for folder in sorted(Path('experiments/batch/cases').iterdir()):
            group = ('pilot' if folder.name in pilot else
                     'new60' if folder.name in chosen else 'other')
            try:
                category, sha = scan(ws, folder)
            except ValueError as error:
                print(folder.name, str(error)[:100])
                category, sha = 'unavailable', ''
            counts[group, category] += 1
            rows.append((folder.name, group, category, sha))
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('w') as stream:
        writer = csv.writer(stream, lineterminator='\n')
        writer.writerow(('case_id', 'group', 'observation', 'context_sha256'))
        writer.writerows(rows)
    print(counts)


if __name__ == '__main__':
    main()
