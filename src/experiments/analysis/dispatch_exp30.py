"""Validate frozen case lists and invoke the usual CLI with explicit IDs."""
import argparse
import os
import shlex
import subprocess
from pathlib import Path
from .four_way import read, selections


def command(plan, phase, arm, jobs):
    selections(plan)
    if phase == 'regression' and arm != 'D':
        raise ValueError('only D runs regression')
    if phase == 'rest':
        ids = [k for k in plan['new30'] if k not in plan['pilot']]
    else:
        ids = plan[phase]
    run = plan['pilot_runs' if phase == 'pilot' else 'runs'][arm]
    if phase == 'regression':
        run = plan.get('regression_run', run)
    if len(ids) != {'pilot': 6, 'regression': 10, 'new30': 30, 'rest': 24}[phase]:
        raise ValueError('invalid case count')
    if not run.startswith('r1_e30_' + arm.lower()):
        raise ValueError('unexpected experiment ID')
    return ['python', '-m', 'experiments', 'run', run,
            '--config', f'configs/e30_{arm.lower()}.toml',
            '--inputs-from', 'batch', '--case', *ids, '--jobs', str(jobs)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=['pilot', 'rest', 'regression', 'new30'])
    parser.add_argument('arms', choices=list('ABCD'), nargs='+')
    parser.add_argument('--jobs', type=int, choices=range(1,5), required=True)
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args()
    folder = Path('analysis/route1/exp30')
    plan = read(folder/'manifest.json')
    commands = [command(plan, args.phase, arm, args.jobs) for arm in args.arms]
    temp = Path('work/exp30/tmp').resolve()
    for argv in commands:
        print('PYTHONPATH=src TMPDIR="$PWD/work/exp30/tmp" '+shlex.join(argv), flush=True)
        if args.execute:
            temp.mkdir(parents=True, exist_ok=True)
            subprocess.run(argv, env=dict(os.environ, PYTHONPATH='src', TMPDIR=str(temp)), check=True)


if __name__ == '__main__':
    main()
