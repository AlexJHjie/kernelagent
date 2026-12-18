"""Retired v3 audit entry point.

The exp30 audit encoded the removed assessment/revision protocol and a fixed
context limit.  Keeping that protocol callable would make old results look
like current experiments, so this archived module fails explicitly.
"""

raise RuntimeError("exp30 audit is retired; use experiments.analysis.exp100_report")
import argparse
import csv
import json
import os
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

from agent.cases import user_message
from agent.composition import base_context
from agent.refinement import CONTEXT_LIMIT
from ..evaluation import review_message
from ..review_cache import complete, effective, fingerprint, inputs, key_for, lookup, profile, sha
from .four_way import ARMS, read, selections
from .guard_coverage import Index
from .verify_exp30 import graph_dir

MODES = dict(A='plain_anchored', B='source_revision', C='single_revision', D='combined_revision')
FIELDS = ('phase', 'case_id', 'arm', 'run', 'status', 'error', 'commit', 'input_sha256', 'draft_sha256',
          'prompt_sha256', 'evidence_sha256', 'source_sha256', 'selected', 'requests', 'responses',
          'max_output_tokens', 'config_sha256', 'patch_sha256', 'apply_check', 'edit_scope',
          'review_key', 'review_sha256', 'cache_hit', 'p0')


def check(condition, message):
    if not condition:
        raise ValueError(message)


def logs(path):
    with path.open(encoding='utf8') as stream:
        return [json.loads(line) for line in stream if line.endswith('\n')]


def inspect_review(run, snapshot, result, links, patch):
    paths = sorted(run.glob('review-*.json'))
    if not paths:
        return dict(status='pending_review')
    receipt = paths[-1]
    review = read(receipt)
    key = key_for(snapshot, result, links, patch)
    data = dict(review_key=key, review_sha256=sha(receipt.read_text()), cache_hit=review['cache_hit'])
    check(review['cache_key'] == key and not review['cache_bypass']
          and review['patch_sha256'] == result['patch_sha256']
          and profile(review['config'], snapshot['instructions']) == snapshot['profile']
          and review['prompt_sha256'] == snapshot['profile']['prompt_sha256'], 'P0 request mismatch')
    if not review.get('success'):
        return dict(data, status='review_failed')
    cache = lookup(run.parents[2] / '.review_cache' / (key + '.json'))
    check(complete(review) and all(cache[k] == review[k] for k in (
        'scores', 'reasons', 'average', 'patch_sha256', 'prompt_sha256')), 'P0 cache mismatch')
    attempt = int(receipt.stem.split('-')[1])
    records = [e for e in logs(run / 'review.jsonl') if e['attempt'] == attempt]
    if review['cache_hit']:
        expected = dict(key=key, source=cache['cache_source'])
        check(cache['cache_source'] == review['cache_source'] and review['usage']['requests'] == 0
              and [e['data'] for e in records if e['event'] == 'cache_hit'] == [expected], 'P0 cache hit mismatch')
    else:
        expected = dict(system=snapshot['instructions'], user=review_message(result['target_commit'], links, patch))
        check([e['data'] for e in records if e['event'] == 'start'] == [expected]
              and effective(review['raw']) == snapshot['expected'], 'P0 prompt or response mismatch')
    return dict(data, p0=True, status='ok')


def inspect_generation(run, arm, result, task, draft, common, reference, provenance):
    config = read(run.parents[1] / 'config.json')
    prompt = (run.parents[1] / 'system.txt').read_text()
    usage, ref, agent = result['usage'], result['refinement'], config['agent']
    mode = MODES[arm]
    check(config['inputs_from'] == 'batch' and config['experiment']['version'] == result['version']
          and agent['mechanisms'] == [mode] and ref['mode'] == mode, 'wrong generation mode')
    check(result['model'] == agent['model'] and result['reasoning_effort'] == agent['reasoning_effort']
          and result['prompt_sha256'] == sha(prompt), 'generation profile mismatch')
    signature = fingerprint(dict(agent={k: v for k, v in agent.items() if k != 'mechanisms'},
                                 sandbox=config['sandbox'], limits=config['limits'], prompt=sha(prompt)))
    check(reference.setdefault('config', signature) == signature, 'unequal generation settings')
    events = logs(run / 'trajectory.jsonl')
    expected = dict(system=prompt, user=user_message(task['crash_report'], task['repro_syz']))
    check([e['data'] for e in events if e['event'] == 'start'] == [expected], 'agent task prompt mismatch')
    check(events[-1]['event'] == 'end' and events[-1]['data'] == result and read(run / 'refinement.json') == ref,
          'result disagrees with trajectory')
    responses = [e['data'] for e in events if e['event'] == 'response']
    check(usage['requests'] == sum(e['event'] == 'request' for e in events)
          and result['turns'] == usage['responses'] == len(responses) == 2, 'unexpected generation budget')
    for response, name in zip(responses, ('assessment', 'revision')):
        check(response['model'] == result['model'] and response['reasoning']['effort'] == result['reasoning_effort']
              and response['tool_choice'] == 'required' and not response['parallel_tool_calls']
              and [t.get('name') for t in response['tools']] == [name]
              and [t['name'] for t in response['output'] if t['type'] == 'function_call'] == [name]
              and response.get('max_output_tokens') in (None, 4096), 'generation response mismatch')
    evidence, = [e['data'] for e in events if e['event'] == 'draft_evidence']
    data = evidence['content']
    check(sha(data) == ref['evidence_sha256'] and len(data) == ref['evidence_chars'] <= CONTEXT_LIMIT
          and ref['input_sha256'] == sha(draft) and all(ref[k] == v for k, v in evidence.items() if k != 'content'),
          'evidence or draft digest mismatch')
    history = ref.get('history', {})
    selected = history.get('selected', [])
    if arm == 'A':
        check(data == common and not history, 'plain context mismatch')
    else:
        check(data.startswith(common + '\n\n') and sha(common) == ref['common_evidence_sha256'],
              'base context mismatch')
        source, *lessons = data[len(common)+2:].split('\n\nEarlier Linux ')
        check(sha(source) == history['source_sha256'] == ref['source_evidence_sha256'],
              'source context mismatch')
        check(len(lessons) == len(set(selected)) == len(selected) <= {'B': 0, 'C': 1, 'D': 2}[arm],
              'unexpected number of sources')
        for lesson, origin in zip(lessons, selected):
            check(origin[:12] in lesson.splitlines()[0] and provenance[origin][task['target_commit']] == '1',
                  'unverified history source')
    return dict(prompt_sha256=sha(prompt), config_sha256=signature, evidence_sha256=sha(data),
                source_sha256=history.get('source_sha256'), selected=' '.join(selected), requests=usage['requests'],
                responses=len(responses), max_output_tokens=' '.join(str(r.get('max_output_tokens')) for r in responses))


def check_patch(ws, result, patch, h0):
    target = result['target_commit']
    ws.git('read-tree', target)
    ws.git('apply', '--cached', '--check', '-', data=patch.encode())
    ws.git('apply', '--cached', '--whitespace=nowarn', '-', data=patch.encode())
    check(ws.diff([], [], 60)['stdout'] == patch, 'patch export mismatch')
    files = ws.git('diff', '--cached', '--no-renames', '--name-only', '-z', target, '--').rstrip('\0').split('\0')
    check(files == result['files'] and set(files) <= set(h0['files']), 'edit outside H0 files')


def inspect_case(ws, rows, snapshot, reference, provenance):
    base = Path('experiments/batch/cases') / rows[0]['case_id']
    h0, upstream, draft = inputs(base)
    task = read(base / 'input.json')
    common = base_context(ws.context(h0, draft), draft)
    check(task['case_id'] == h0['case_id'] and task['target_commit'] == h0['target_commit'], 'H0 input mismatch')
    for row in rows:
        run = Path('experiments') / row['run'] / 'cases' / row['case_id']
        row.update(commit=h0['target_commit'], input_sha256=sha((base / 'input.json').read_text()),
                   draft_sha256=sha(draft))
        if not (run / 'result.json').exists():
            row.update(status='missing')
            continue
        if not read(run / 'result.json')['generated']:
            row.update(status='generation_failed')
            continue
        try:
            result, links, patch = inputs(run)
            check(read(run / 'input.json') == task and result['target_commit'] == task['target_commit']
                  and links == upstream, 'task, target or upstream links differ from H0')
            row.update(inspect_generation(run, row['arm'], result, task, draft, common, reference, provenance))
            check_patch(ws, result, patch, h0)
            row.update(patch_sha256=sha(patch), apply_check=True, edit_scope=True)
            row.update(inspect_review(run, snapshot, result, links, patch))
        except (ValueError, OSError, KeyError, TypeError, IndexError) as exc:
            row.update(status='invalid', error=str(exc)[:240])
    audited = {r['arm']: r for r in rows if r.get('apply_check') and r['arm'] != 'A'}
    if len({r['source_sha256'] for r in audited.values()}) > 1 or (
            'C' in audited and 'D' in audited and audited['C']['selected'].split() != audited['D']['selected'].split()[:1]):
        for row in audited.values():
            row.update(status='invalid', error='unequal source context or first history item')


def audit(folder, out, pilot=False):
    plan = read(folder / 'manifest.json')
    phases = selections(plan, pilot)
    lock = read(Path('configs/reviewer.lock.json'))
    snapshot = dict(instructions=Path('prompts/reviewer.txt').read_text(), profile=lock['request_profile'],
                    expected=lock['response'])
    check(sha(snapshot['instructions']) == snapshot['profile']['prompt_sha256'], 'P0 instructions differ from lock')
    with (folder / 'provenance.csv').open(encoding='utf8') as stream:
        provenance = {row['origin']: row for row in csv.DictReader(stream)}
    checked, reference = [], {}
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(['git', 'init', '-q', '--template=', tmp], check=True)
        ws = Index(tmp)
        ws.env = dict(os.environ, GIT_ALTERNATE_OBJECT_DIRECTORIES=str((graph_dir() / 'objects').resolve()))
        for phase, (keys, runs) in phases.items():
            for key in keys:
                rows = [dict(phase=phase, case_id=key, arm=a, run=runs[a]) for a in ARMS if a in runs]
                inspect_case(ws, rows, snapshot, reference, provenance)
                checked.extend(rows)
    out.mkdir(parents=True, exist_ok=True)
    with (out / 'audit.csv').open('w', encoding='utf8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS, lineterminator='\n')
        writer.writeheader()
        writer.writerows(checked)
    counts = Counter(r['status'] for r in checked)
    print(dict(counts))
    if counts['invalid']:
        raise ValueError('audit mismatch, see audit.csv')
    return counts


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--pilot', action='store_true')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    audit(args.folder, args.output or (args.folder / 'pilot' if args.pilot else args.folder), args.pilot)
