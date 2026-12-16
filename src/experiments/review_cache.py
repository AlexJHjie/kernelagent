"""Content-addressed review records. The first complete evaluation wins."""
import fcntl
import hashlib
import json
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from statistics import mean

from .evaluation import DIMENSIONS, review_message


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def fingerprint(data):
    return sha(json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':')))


def profile(config, instructions):
    # The endpoint participates in equality, but credentials are never cache data.
    request = {k: v for k, v in config.items() if k not in
               ('prompt', 'api_key_env', 'base_url', 'prices', 'lock')}
    return dict(request=request, endpoint_sha256=sha(config['base_url'].rstrip('/')),
                prompt_sha256=sha(instructions), tools=['web_search'], protocol=1)


def effective(raw):
    return dict(model=raw.get('model'), reasoning_effort=(raw.get('reasoning') or {}).get('effort'),
                temperature=raw.get('temperature'), top_p=raw.get('top_p'),
                tool_choice=raw.get('tool_choice'), tools=[t['type'] for t in raw.get('tools', [])])


def freeze(cfg):
    """Read once before launching workers. Keep the snapshot outside config.json."""
    config = cfg['reviewer']
    instructions = Path(config['prompt']).read_text(encoding='utf-8')
    actual = profile(config, instructions)
    lock = json.loads(Path(config['lock']).read_text()) if config.get('lock') else None
    if lock is not None and (not lock.get('response') or actual != lock.get('request_profile')):
        raise ValueError('reviewer settings or prompt differ from the locked profile')
    return dict(instructions=instructions, profile=actual,
                expected=lock['response'] if lock else None)


def inputs(folder):
    case = json.loads((folder/'result.json').read_text())
    if case['case_id'] != folder.name or not case['target_commit']:
        raise ValueError('case ID or target missing/mismatched')
    patch = (folder/'candidate.patch').read_bytes().decode()
    if not patch or sha(patch) != case['patch_sha256']:
        raise ValueError('candidate changed')
    links = json.loads((folder/'upstream.json').read_text())
    if not links or not isinstance(links, list) or not all(isinstance(x,str) and x for x in links):
        raise ValueError('invalid upstream links')
    return case, links, patch


def key_for(snapshot, case, links, patch):
    return fingerprint(dict(profile=snapshot['profile'], expected=snapshot['expected'],
                            case_id=case['case_id'], target_commit=case['target_commit'],
                            upstream=links, patch_sha256=case['patch_sha256'],
                            message_sha256=sha(review_message(case['target_commit'], links, patch))))


def complete(outcome):
    scores = outcome.get('scores', {})
    reasons = outcome.get('reasons', {})
    return (outcome.get('success') is True and all(
        type(scores.get(k)) is int and 1 <= scores[k] <= 10 and reasons.get(k)
        for k in DIMENSIONS) and mean(scores[k] for k in DIMENSIONS) == outcome.get('average'))


@contextmanager
def locked(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def store(path, review, source):
    if path.exists() or not complete(review):
        return False
    entry = dict(source=source, **{k:review[k] for k in
                 ('scores','reasons','average','prompt_sha256','patch_sha256','success')})
    entry['record_sha256'] = fingerprint(entry)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(entry,ensure_ascii=False,indent=2))
    tmp.replace(path)
    return True


def lookup(path):
    record = json.loads(path.read_text())
    checksum = record.pop('record_sha256')
    if checksum != fingerprint(record) or not complete(record):
        raise ValueError('invalid review cache record')
    source = record.pop('source')
    return dict(record, cache_source=source, raw=None,
                usage=dict(requests=0, responses=0, total=0, searches=0, cost=0))


def seed(root, cache, snapshot):
    """Explicit import, validating the archived request, receipt, patch and scores."""
    counts = Counter()
    for path in sorted(root.glob('cases/*/review-*.json')):
        review = json.loads(path.read_text())
        if not complete(review) or review.get('cache_hit') or review.get('cache_bypass'):
            counts['ineligible'] += 1
            continue
        case, links, patch = inputs(path.parent)
        if (profile(review['config'], snapshot['instructions']) != snapshot['profile']
                or review['prompt_sha256'] != snapshot['profile']['prompt_sha256']
                or review['patch_sha256'] != case['patch_sha256']
                or (snapshot['expected'] and effective(review['raw']) != snapshot['expected'])):
            counts['mismatch'] += 1
            continue
        attempt = int(path.stem.split('-')[-1])
        with (path.parent/'review.jsonl').open() as stream:
            original = next((e['data'] for e in map(json.loads,stream)
                             if e['attempt']==attempt and e['event']=='start'), None)
        if original != dict(system=snapshot['instructions'],
                            user=review_message(case['target_commit'],links,patch)):
            counts['mismatch'] += 1
            continue
        key = key_for(snapshot,case,links,patch)
        target = cache/(key+'.json')
        with locked(target):
            added = store(target,review,str(path))
        counts['imported' if added else 'existing'] += 1
    return dict(counts)
