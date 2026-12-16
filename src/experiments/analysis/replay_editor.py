"""Replay the ten recorded C2 requests on fresh indices with no model or reviewer."""
import csv
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from agent.patching import normalize
from agent.refinement import digest
from .guard_coverage import Index


def replay(ws, directory, case):
    folder = Path('experiments/r1_guard_c2/cases') / case
    draft = (Path('experiments/batch/cases') / case / 'candidate.patch').read_text()
    old = (folder/'candidate.patch').read_text()
    record = json.loads((folder/'refinement.json').read_text())
    if digest(draft) != record['input_sha256']:
        raise ValueError('draft mismatch')
    ws.context(json.loads((folder/'input.json').read_text()), draft)
    events = [json.loads(line) for line in (folder/'trajectory.jsonl').read_text().splitlines()]
    edit, = [json.loads(m['arguments'])['patch'] for e in events if e['event']=='response'
             for m in e['data']['output'] if m.get('name')=='revision']
    status = 'keep'
    hunks = []
    if record['history']['status'] == 'abstain':
        status = 'abstain'
    elif edit:
        read = lambda path: ws.git('cat-file', 'blob', ':'+path)
        diff, names = normalize(edit, read, check_positions=True)
        if not set(names) <= set(ws.diff(['--name-only'], [], 60)['stdout'].splitlines()):
            raise ValueError('outside draft')
        hunks = re.findall(r'(?m)^@@ -(\d+),', diff.decode())
        ws.git('apply', '--cached', '--unidiff-zero', '--whitespace=nowarn', '-', data=diff)
        status = 'applied'
    new = ws.diff([], [], 60)['stdout']
    if old != new:
        if record['revision_status'] != 'apply_failed' or status != 'applied':
            raise ValueError('previous success changed')
        (directory/(case+'.patch')).write_text(new)
    return [case, record['revision_status'], status, ' '.join(hunks), old == new,
            digest(edit), digest(draft), digest(new)]


def main():
    folder = Path('analysis/route1/exp30/editor')
    folder.mkdir(parents=True, exist_ok=True)
    ids = json.loads((folder.parent.parent/'manifest.json').read_text())['round2']
    with tempfile.TemporaryDirectory() as temp:
        subprocess.run(['git', 'init', '-q', '--template=', temp], check=True)
        ws = Index(temp)
        ws.env = dict(os.environ, GIT_ALTERNATE_OBJECT_DIRECTORIES=str(
            Path('work/cache/linux.git/objects').resolve()))
        rows = [replay(ws, folder, case) for case in ids]
    with (folder/'replay.csv').open('w') as out:
        writer = csv.writer(out, lineterminator='\n')
        writer.writerow(('case_id', 'c2_status', 'replayed_status', 'draft_lines', 'same_as_c2',
                         'request_patch_sha256', 'draft_sha256', 'replayed_sha256'))
        writer.writerows(rows)


if __name__ == '__main__':
    main()
