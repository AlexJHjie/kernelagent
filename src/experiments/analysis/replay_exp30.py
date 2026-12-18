"""Verify the archived exp30 editor trial with its original offline replay script.

Run from the project root. All generated files stay in a temporary directory.
No live repair code, credentials, model calls or reviewer profiles are used.
"""
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

# This commit includes both replay drivers and the sources frozen for exp30 v5.
SNAPSHOT = '381f6aa7eda34ea02f20f57017facf9cb308bbdb'
ROOT = Path('analysis/route1/exp30')
FALLBACK = 'For read-only receipt checks, run python -m experiments.analysis.check_exp30_archive.'


def verify_replay(*, final=False):
    script, receipt = (('replay_final', 'final/replay.csv') if final else
                       ('replay_exp30', 'editor/replay_v3.csv'))
    with tempfile.TemporaryDirectory(prefix='exp30-replay-') as tmp:
        root = Path(tmp)
        archive = root / 'sources.zip'
        # Do not fetch a missing commit from a remote or resolve replacement refs.
        subprocess.run(['git', '--no-replace-objects', 'archive', '--format=zip',
                        f'--output={archive}', SNAPSHOT, '--', 'src'], check=True,
                       env=dict(PATH='/usr/bin:/bin', GIT_NO_LAZY_FETCH='1', GIT_ALLOW_PROTOCOL=''))
        with zipfile.ZipFile(archive) as sources:
            sources.extractall(root)
        for name in ('experiments', 'work/cache/linux.git'):
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.symlink_to(Path(name).resolve(strict=True), target_is_directory=True)
        for name in (('manifest.json',) if final else ('v3/manifest.json', 'v4/frozen.sha256')):
            path = root / ROOT / name
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, path)
        output = root / ROOT / receipt
        output.parent.mkdir(parents=True)
        subprocess.run([sys.executable, '-s', '-B', '-m', f'experiments.analysis.{script}'],
                       cwd=root, check=True, env=dict(PATH='/usr/bin:/bin', PYTHONPATH=str(root / 'src')))
        for path in (output, *output.parent.glob('*.patch')):
            saved = ROOT / path.relative_to(root / ROOT)
            if path.read_bytes() != saved.read_bytes():
                raise ValueError(f'archived replay differs from {saved}')
        print(f'Verified {ROOT / receipt} against the offline replay from {SNAPSHOT[:12]}.')


def main(*, final=False):
    try:
        verify_replay(final=final)
    except (OSError, subprocess.CalledProcessError, zipfile.BadZipFile, ValueError) as error:
        raise SystemExit(f'Could not verify the archived exp30 replay. {error}\n{FALLBACK}') from error


if __name__ == '__main__':
    main()
