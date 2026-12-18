"""Read-only identifier and ancestral change lookup for the repair planner."""
import re


def tokens(text):
    names = set(re.findall(r"[a-z][a-z_0-9]{3,}", str(text).lower()))
    families = {'_'.join(n.split('_')[:2]) for n in names if n.count('_') >= 2}
    return (names | families | {p for n in names for p in n.split('_') if len(p) >= 4}) - {
        'return', 'goto', 'else', 'static', 'void', 'struct', 'true', 'false', 'null',
        'linux', 'signed', 'unsigned', 'size_t', 'const', 'inline'}


def load_change(ws, item):
    """Return added lines from a strictly ancestral commit, without the patch."""
    commit = getattr(item, 'commit', '')
    path = getattr(item, 'path', '')
    if commit == ws.target or not re.fullmatch(r'[a-f0-9]{40}', commit):
        return None
    try:
        ws.git('merge-base', '--is-ancestor', commit, ws.target)
        diff = ws.git('show', '--format=', '--no-ext-diff', '--no-textconv',
                      '--no-renames', '-U0', commit, '--', path)
    except ValueError:
        return None
    lines = [line[1:].strip() for line in diff.splitlines()
             if line.startswith('+') and not line.startswith('+++')]
    return '\n'.join(lines).strip() or None
