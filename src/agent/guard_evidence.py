"""Local witnesses for incomplete guards in an applied kernel draft.

These are deliberately narrow source queries, not a C parser. Each returns
an observation the model must still check, never a proposed replacement.
"""
import re
from dataclasses import dataclass
from pathlib import PurePosixPath


@dataclass(frozen=True)
class Observation:
    relation: str
    question: str
    witness: str
    selector: tuple[str, str] | None = None


class Source:
    """Read bounded excerpts from tracked C files at the original revision."""
    def __init__(self, ws):
        self.ws = ws
        self.files = {}

    def read(self, path):
        if path not in self.files:
            if len(self.files) >= 12 or not re.fullmatch(r'(?:[A-Za-z0-9_+-]+/)+[\w+-]+\.[ch]', path):
                return []
            try:
                blob = self.ws.git('cat-file', 'blob', self.ws.target + ':' + path)
            except ValueError:
                blob = ''
            self.files[path] = blob.splitlines()
        return self.files[path]

    def excerpt(self, path, pattern, before=0, after=0, count=1):
        lines = self.read(path)
        indices = set()
        for i, line in enumerate(lines):
            if re.search(pattern, line):
                indices.update(range(max(0, i-before), min(len(lines), i+after+1)))
                count -= 1
                if not count:
                    break
        if not indices:
            return ''
        return path + '\n' + '\n'.join(f'{i+1} {lines[i][:180]}' for i in sorted(indices))


def identities(src, added, applied):
    for arg in re.findall(r'\bif\s*\(\s*!(\w+)\s*\)', added):
        if (re.search(r'\bchar\s*\*\s*' + arg + r'\b', applied)
                and re.search(r'\b(?:kern_path|path_lookup|[a-z_]*lookup_bdev)\(\s*' + arg + r'\b', applied)
                and not re.search(r'!\s*\*' + arg + r'\b|' + arg + r'\[0\]|strlen\(' + arg, applied)):
            peer = src.excerpt('fs/block_dev.c', r'!([a-z_]\w*)\s*\|\|\s*!\*\1\)', 1, 5)
            if peer:
                yield Observation('string', f'Is {arg} a required name? Compare missing and empty inputs.', peer)

    for classifier in re.findall(r'\bis_(?:multicast|zero)_(\w+)\(', added):
        valid = 'is_valid_' + classifier
        if classifier != 'ether_addr' or valid in applied:
            continue
        body = src.excerpt('include/linux/etherdevice.h', rf'\bbool {valid}\(', after=5)
        if 'is_multicast_' in body and 'is_zero_' in body:
            yield Observation('identity', 'Does this field identify a peer or a destination? '
                              'Which invalid classes does the new predicate exclude?', body)


def selectors(src, path, added, removed, applied):
    # A changed comparison need not validate the selector itself. Derive
    # candidate sentinel names from enum prefixes, then require a table extent.
    for prefix in sorted(set(re.findall(r'!=\s*([A-Z][A-Z0-9_]+_)[A-Z0-9]+\b', added))):
        maximum = prefix + 'MAX'
        if prefix not in removed or maximum in applied:
            continue
        family = prefix.split('_')[0].lower()
        extent = src.excerpt(f'include/net/{family}.h', rf'\[{maximum}\]')
        if extent:
            enum = src.excerpt(f'include/uapi/linux/{family}.h', rf'#define\s+{prefix}', count=12)
            yield Observation('range', 'Can the selector violate a table bound independently of '
                              'the original compatibility rule? Check both constraints separately.',
                              extent + '\n' + enum)

    # Look for an equality becoming a bit test with the original input
    # validation still shared across multiple consumers.
    for flag in re.findall(r'&\s*([A-Z][A-Z0-9_]+_ALL)\b', added):
        mask = flag[:-3] + 'MASK'
        if not re.search(r'==\s*' + flag + r'\b', removed) or mask not in applied or mask in added:
            continue
        checks = src.excerpt(path, rf'&\s*~\(.*{mask}.*{flag}', before=2, after=2, count=3)
        header = 'include/uapi/linux/' + flag.split('_')[0].lower() + '.h'
        layout = src.excerpt(header, rf'\b(?:{flag}\s*=|define\s+{mask}\s)', 4, 4, 2)
        if checks.count(flag) >= 2 and flag in layout and mask in layout:
            peer = src.excerpt(path, rf'if\s*\(\w+\s*&\s*{flag}\)', after=4)
            yield Observation('options', 'Compare the repeated input guards with the dispatch edit. '
                              'Which combinations are valid before either consumer or early return?',
                              '\n'.join([layout, checks, peer]), (path, flag))


def scale(src, path, added, applied, report):
    if not path.startswith('fs/') or not re.search('shift|exponent', report, re.I):
        return
    # Recover the caller's units and failure path beyond the edited decoder.
    if '<<' in added and re.search(r'>=\s*(16|32|64)\b', added):
        units = src.excerpt(path, r'(?i)/\*.*size.*\d+.*\.\.\..*\d+[km]', before=6, after=4)
        calls = re.findall(r'(\w+)\s*=\s*(\w+)\(', units)
        if calls and any(re.search(r'\b' + callee + r'\(', applied) for _, callee in calls):
            yield Observation('scale', 'Compare the encoded exponent to the caller’s documented '
                              'size range in base units. Trace how it rejects an invalid decode.', units)
    # Logarithms for a subunit can differ from the whole-volume limit.
    bounds = set(re.findall(r'\bL2[A-Z0-9_]+\b', added))
    if len(bounds) >= 2 and not re.search(r'-\s*L2', added):
        producer = src.excerpt(path, r'return\s*\(\w+\s*-\s*L2\w+\)', before=24)
        derived = set(re.findall(r'\bL2[A-Z0-9_]+\b', producer))
        if derived & bounds and derived - bounds:
            header = str(PurePosixPath(path).with_suffix('.h'))
            definitions = src.excerpt(header, r'#define\s+(?:' + '|'.join(sorted(derived | bounds)) + r')\b',
                                      count=6)
            if all(name in definitions for name in derived | bounds):
                yield Observation('scale', 'Derive the maximum for this subunit using the producer’s '
                                  'formula. Does the draft use the whole-volume maximum directly?',
                                  definitions + '\n' + producer)


def consumers(src, path, added, applied):
    for field in re.findall(r'->(\w+)\s*>\s*sizeof\(', added):
        contract = src.excerpt(path, rf'\.{field}\s*=\s*sizeof\(struct\b', before=15, after=2)
        if contract and 'kmemdup(' in applied and '->data' in contract:
            yield Observation('representation', 'Compare storage in both branches with how the module '
                              'interprets it. Does byte capacity alone establish the representation?', contract)

    # A conditional producer followed by unconditional serialization. Match
    # the very same local, not other attributes in the enclosing function.
    for obj in re.findall(r'\bif\s*\([^\n]+\)\s*\n\s*\w+\(.*?&(\w+)\s*\);', added):
        uses = re.findall(rf'(?m)^([ \t]+)if \(nla_put_\w+\(.*?\b{obj}\.', applied)
        guard = re.search(r'(?m)^([ \t]+)if\s*\(', added)
        if guard and uses.count(guard[1]) >= 2:
            writes = src.excerpt(path, rf'nla_put_\w+\(.*?\b{obj}\.', count=6)
            if writes:
                yield Observation('presence', f'{obj} is filled under a condition. Compare the '
                                  'following attribute writes at the outer indentation. Is the group optional?', writes)


def observations(ws, context, report):
    src = Source(ws)
    for section in context.split('\ndiff --git ')[1:]:
        dest = re.search(r'^\+\+\+ b/(\S+\.c)$', section, re.M)
        if not dest:
            continue
        path = dest[1]
        lines = section[dest.end():].splitlines()
        added, removed, applied = ('\n'.join(s[1:] for s in lines if s and s[0] in signs)
                                   for signs in ('+', '-', ' +'))
        if not re.search(r'\bif\s*\(|[<>]=?', added):
            continue
        yield from identities(src, added, applied)
        yield from selectors(src, path, added, removed, applied)
        yield from scale(src, path, added, applied, report)
        yield from consumers(src, path, added, applied)
