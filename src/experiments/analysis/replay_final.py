"""Verify every final model input and replay both original tool calls offline."""
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from agent import feedback, refinement
from agent.cases import user_message
from .audit_exp30 import check, logs
from .four_way import ARMS, read, selections, write
from .replay_exp30 import MODES, ROOT, Recording, SandboxIndex
from .verify_exp30 import graph_dir


def replay(task):
    key, runs = task
    base = Path('experiments/batch/cases') / key
    case = read(base / 'input.json')
    draft = (base/'candidate.patch').read_text()
    check(refinement.digest(draft)==read(base/'result.json')['patch_sha256'], 'H0 mismatch')
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        ws = SandboxIndex(tmp)
        ws.env = dict(PATH='/usr/bin:/bin', GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_NOSYSTEM='1',
                      GIT_NO_REPLACE_OBJECTS='1',
                      GIT_ALTERNATE_OBJECT_DIRECTORIES=str((graph_dir()/'objects').resolve()))
        subprocess.run(['git','init','-q','--template=',tmp], env=ws.env, check=True)
        ws.target = case['target_commit']
        for arm in ARMS:
            if arm not in runs:
                continue
            folder = Path('experiments')/runs[arm]/'cases'/key
            events = logs(folder/'trajectory.jsonl')
            model = Recording(events)
            model.history.append(dict(role='user', content=user_message(case['crash_report'], case['repro_syz'])))
            ws.positions = []
            ws.git('read-tree', ws.target)
            ref = refinement.prepare(ws, model, MODES[arm], draft)
            evidence, = [e['data'] for e in events if e['event']=='draft_evidence']
            check(dict(ref,content=model.history[-1]['content'])==evidence, 'different evidence '+str(folder))
            ws.positions = []
            feedback.revise(ws, model, ref, draft)
            actual, _ = ws.export()
            recorded = read(folder/'refinement.json')
            check(actual.encode()==(folder/'candidate.patch').read_bytes(), 'export mismatch '+str(folder))
            # Recording carries no live provider counters.
            ref.update(assessment_tokens=recorded['assessment_tokens'], changed=actual!=draft)
            check(recorded==ref, 'different revision outcome '+str(folder))
            rows.append([key,arm,runs[arm],ref['evidence_chars'],ref['evidence_sha256'],
                         ref['revision_status'],' / '.join(ws.positions),refinement.digest(actual)])
    return rows


def main():
    plan = read(ROOT/'manifest.json')
    tasks = [(key,runs) for ids,runs in selections(plan).values() for key in ids]
    with ThreadPoolExecutor(4) as pool:
        rows = [row for group in pool.map(replay,tasks) for row in group]
    check(len(rows)==130,'expected full trial')
    write(ROOT/'final/replay.csv', ('case_id','arm','run','evidence_chars','evidence_sha256',
                                    'revision_status','apply_starts','patch_sha256'),rows)
    print(f'{len(rows)} offline replays match final evidence, decisions and patches.')


if __name__=='__main__':
    main()
