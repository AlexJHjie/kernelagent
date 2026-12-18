"""Translate context edits to one Git patch before touching the working tree."""
import re
from collections.abc import Callable
from functools import cache

from .history import TREE, safe

BEGIN = "*** Begin Patch"
END = "*** End Patch"
EOF = "*** End of File"
ADD = "*** Add File: "
UPDATE = "*** Update File: "
NO_NL = r"\ No newline at end of file"
RANGE = re.compile(r"@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@.*")


class MissingContext(ValueError):
    """The forward cursor could not locate the requested text."""


def function_bounds(source: list[str], symbol: str, name: str, *,
                    standalone_brace: bool = False) -> tuple[int, int]:
    """Only accept a unique C definition with a conventional top-level body."""
    if not re.fullmatch(r'[a-zA-Z_]\w*', symbol):
        raise ValueError(f"{name}: invalid function anchor")
    # Require a declaration at column zero, ignore prototypes and calls, and
    # bound the search at the closing brace, even if the requested text moved.
    signature = re.compile(r'^(?:[A-Za-z_]\w*[ \t*]+)*' + symbol + r'\s*\(')
    blocks = []
    for i, line in enumerate(source):
        if not signature.match(line):
            continue
        declaration = '\n'.join(source[i:i+16])
        opening = re.match(r'[^{};]*\)\s*\{', declaration)
        if not opening:
            continue
        first = i + opening[0].count('\n')
        if standalone_brace and source[first] != "{":
            # A one-line definition has no following column-zero closing
            # brace. Do not let the scan silently skip a duplicate definition.
            raise ValueError(f"{name}: unsupported or duplicate function anchor {symbol}")
        for end in range(first+1, len(source)):
            if source[end].startswith('{'):
                if standalone_brace:
                    raise ValueError(f"{name}: cannot establish function boundary for {symbol}")
                break
            if source[end].startswith('}'):
                blocks.append((i, end + 1))
                break
        else:
            raise ValueError(f"{name}: unterminated function anchor")
    if len(blocks) != 1:
        raise ValueError(f"{name}: ambiguous or missing function anchor {symbol}")
    return blocks[0]


def locate(source: list[str], pattern: list[str], start: int, eof: bool, name: str,
           *, stop: int | None = None, repeat: int = 1, exact_only: bool = False) -> int:
    """An identical run of N edits may consume exactly N disjoint exact matches."""
    last = (len(source) if stop is None else stop) - len(pattern)
    variants = (lambda text: text, str.rstrip, str.strip)
    for trim in (variants[:1] if exact_only else variants):
        wanted = [trim(line) for line in pattern]
        matches = []
        for pos in range(max(start, last) if eof else start, last + 1):
            if trim(source[pos]) != wanted[0]:
                continue
            if all(trim(source[pos+i]) == value for i, value in enumerate(wanted)):
                if len(matches) >= repeat or (matches and matches[-1]+len(pattern) > pos):
                    raise ValueError(
                        f"{name}: ambiguous context at lines {matches[0] + 1} and {pos + 1}. "
                        "Re-read both sites and include unique surrounding lines. "
                        "For C functions use @@ function NAME instead of @@.")
                matches.append(pos)
        if len(matches) == repeat:
            return matches[0]
        if repeat > 1:
            raise ValueError(f"{name}: repeated edits need the same number of exact matches")
    if exact_only:
        raise ValueError(f"{name}: exact context not found inside the anchored function. "
                         "Re-read it and preserve indentation.")
    raise MissingContext(f"{name}: context not found, re-read the current file")


# Strip C comments and quoted literals before counting structural braces. Leave
# unterminated tokens visible so unsupported syntax fails closed.
_C_LITERAL = re.compile(
    r'//[^\n]*|/\*.*?\*/|"(?:[^"\\\n]|\\.)*"|' + r"'(?:[^'\\\n]|\\.)*'", re.S)


def _code(text, name):
    clean = _C_LITERAL.sub(lambda m: "\n" * m[0].count("\n"), text)
    if any(token in clean for token in ("/*", "*/", '"', "'")):
        raise ValueError(f"{name}: unverified C comment or literal in anchored scope")
    return clean


def _check_body(text, name):
    """Both the original and edited body must keep the same outer braces."""
    code = _code(text, name)
    if not code.endswith("\n}") or re.search(r"(?m)^[ \t]*#|\\$", text):
        raise ValueError(f"{name}: unsupported function boundary or preprocessor directive")
    depth = 0
    for brace in re.findall(r"[{}]", code[:-1]):
        depth += 1 if brace == "{" else -1
        if depth < 1:
            raise ValueError(f"{name}: edit escapes the anchored function")
    if depth != 1:
        raise ValueError(f"{name}: unbalanced C function body")


def _declaration_scope(source, body, cursor, name):
    """Recognize an exact prefix of a conventional file-scope C definition."""
    header = [line[1:] for line in body]
    match = re.match(r"(?:(?:static|inline|__inline|const|unsigned|signed|long)[ \t]+)*"
                     r"(?:void|bool|int|char|short|long|size_t|ssize_t|struct[ \t]+\w+)"
                     r"[ \t*]+([A-Za-z_]\w*)[ \t]*\(", header[0])
    if not match or source.count(header[0]) != 1:
        raise ValueError(f"{name}: expected the exact first line of one C function definition")
    symbol = match[1]
    begin, stop = function_bounds(source, symbol, name, standalone_brace=True)
    if begin < cursor:
        raise ValueError(f"{name}: repeated or out-of-order function anchor {symbol}")
    # A first line may stop midway through a multiline parameter list. Verify
    # the remaining signature in the source and every supplied line verbatim.
    opening = next((i for i in range(begin + 1, stop) if source[i] == "{"), None)
    if (opening is None or source[stop - 1] != "}" or len(header) > opening - begin + 1
            or source[begin:begin + len(header)] != header
            or not re.fullmatch(r"[\w\s*,\[\]]*\)", "\n".join(source[begin:opening])[match.end():])):
        raise ValueError(f"{name}: stale or unsupported C function declaration for {symbol}")
    # Reject declarations inside comments or nested bodies. Conservatively
    # decline preprocessor-dependent or unbalanced scopes rather than widening
    # the search to the next function.
    prefix = _code("\n".join(source[:begin]), name)
    conditions = re.findall(r"(?m)^[ \t]*#[ \t]*(if|ifdef|ifndef|endif)\b", prefix)
    if (prefix.endswith("\\") or (begin and source[begin - 1].endswith("\\"))
            or prefix.count("{") != prefix.count("}")
            or len(conditions) != 2 * conditions.count("endif")):
        raise ValueError(f"{name}: cannot verify file-scope function {symbol}")
    _check_body("\n".join(source[opening:stop]), name)
    return opening + 1, stop


def _scoped_edit(source, body, cursor, scope, name):
    """Require one exact match in the entire function, even for later hunks."""
    begin, stop = scope
    old = [line[1:] for line in body if line[0] in " -"]
    new = [line[1:] for line in body if line[0] in " +"]
    if old == new or not any(line.strip(" \t{}") for line in old):
        raise ValueError(f"{name}: include an existing statement and a real change in this function")
    start = locate(source, old, begin, False, name, stop=stop, exact_only=True)
    end = start + len(old)
    if start < cursor:
        raise ValueError(f"{name}: overlapping or out-of-order edits in anchored function")
    if end == stop and body[-1] != " }":
        raise ValueError(f"{name}: keep the closing brace as the last context line")
    _check_body("\n".join(source[begin - 1:start] + new + source[end:stop]), name)
    return start, end, body


def context_hunk(source: list[str], body: list[str], cursor: int, anchor: str,
                 eof: bool, name: str, repeat: int = 1) -> tuple[int, int, list[str]]:
    stop = len(source)
    if anchor.startswith("function "):
        begin, stop = function_bounds(source, anchor[9:].strip(), name)
        cursor = max(cursor, begin)
    elif anchor:
        # A line anchor must be unique in the entire file, even for later hunks.
        pos = locate(source, [anchor], 0, False, name)
        cursor = max(cursor, pos + 1)
        if name.endswith(('.c', '.h')):
            stop = next((i+1 for i in range(pos, stop) if source[i].startswith('}')), stop)
    old = [line[1:] for line in body if line[0] in " -"]
    if anchor and (not old or (eof and stop < len(source))):
        raise ValueError(f"{name}: include existing lines within the requested anchor")
    start = locate(source, old, cursor, eof, name, stop=stop, repeat=repeat) if old else len(source)
    pos = start
    exact = []
    for line in body:
        if line[0] == "+":
            exact.append(line)
        else:
            exact.append(line[0] + source[pos])
            pos += 1
    return start, pos, exact


def _ordered_updates(lines, read):
    """Retry only plain Codex updates, proving every placement on the same draft."""
    if lines[0] != BEGIN or lines[-1] != END:
        return None
    out = [BEGIN]
    changed = False
    i = 1
    while i < len(lines)-1:
        if not lines[i].startswith(UPDATE):
            return None
        name = safe(lines[i][len(UPDATE):].strip().removeprefix(TREE + "/"))
        out.append(lines[i])
        i += 1
        source = read(name).removesuffix("\n").split("\n")
        spans = []
        while i < len(lines)-1 and lines[i] == "@@":
            begin = i
            i += 1
            while i < len(lines)-1 and lines[i].startswith((" ", "-", "+")):
                if lines[i].startswith(("--- ", "+++ b/")):
                    return None
                i += 1
            body = lines[begin+1:i]
            if not any(row.startswith(("+", "-")) for row in body):
                return None  # A standalone declaration must never participate in reordering.
            old = [row[1:] for row in body if row[0] in " -"]
            if not any(row.strip() for row in old):
                return None
            # locate rejects multiple matches. Do not accept a whitespace
            # approximation even if the ordinary forward parser would.
            start = locate(source, old, 0, False, name)
            end = start + len(old)
            if source[start:end] != old:
                return None
            spans.append((start, end, lines[begin:i]))
        if not spans:
            return None
        ordered = sorted(spans, key=lambda span: span[0])
        if any(a[1] > b[0] for a, b in zip(ordered, ordered[1:])):
            return None
        changed |= ordered != spans
        for _, _, hunk in ordered:
            out.extend(hunk)
    return out + [END] if changed else None


def normalize(patch: str, read: Callable[[str], str], *,
              check_positions: bool = False) -> tuple[bytes, list[str]]:
    """Accept Codex add/update blocks, plain unified diffs and unnumbered @@ hunks."""
    if not isinstance(patch, str) or "\x00" in patch:
        raise ValueError("expected a text patch")
    # Keep CR bytes in unified diff bodies produced by Git for CRLF files.
    if patch.lstrip("\r\n").partition("\n")[0].endswith("\r"):
        patch = patch.replace("\r\n", "\n")
    lines = patch.strip("\n").split("\n")
    if not check_positions:
        return _normalize(lines, read, False)
    read = cache(read)
    try:
        return _normalize(lines.copy(), read, True)
    except MissingContext:
        ordered = _ordered_updates(lines, read)
        if ordered is None:
            raise
        return _normalize(ordered, read, True)


def _normalize(lines, read, check_positions):
    wrapped = lines[0] == BEGIN
    if wrapped:
        if lines[-1] != END:
            raise ValueError("missing *** End Patch")
        lines.pop(0)
        # Models occasionally emit the outer wrapper twice.  It carries no
        # edit semantics, so discard repeated wrappers before parsing file
        # headers while keeping malformed inner content subject to normal
        # validation.
        while lines and lines[0] == BEGIN:
            lines.pop(0)
    if lines and lines[-1] == END:
        lines.pop()
    output, names = [], []
    i = 0
    while i < len(lines):
        header = lines[i]
        i += 1
        if header.startswith(("diff --git ", "index ", "new file mode 100644")):
            continue
        codex = header.startswith((ADD, UPDATE))
        if codex:
            new = header.startswith(ADD)
            path = header[len(ADD if new else UPDATE):].strip()
            name = safe(path.removeprefix(TREE + "/"))
        elif header.startswith("--- ") and i < len(lines) and lines[i].startswith("+++ b/"):
            name = safe(lines[i][6:].rstrip("\t"))
            i += 1
            old = header[4:].rstrip("\t")
            new = old == "/dev/null"
            if not new and old != "a/" + name:
                raise ValueError("file rename is not supported")
        else:
            raise ValueError(f"line {i}: expected *** Update File: path, *** Add File: path or unified headers")
        if name == "." or name in names:
            raise ValueError(f"invalid or duplicate path: {name}")
        names.append(name)
        output.extend(["--- /dev/null" if new else "--- a/"+name, "+++ b/"+name])
        source = None
        crlf = missing_lf = False
        cursor = delta = hunks = 0
        scope = None
        has_numbered = False
        needs_edit = False
        while i < len(lines):
            marker = lines[i]
            bare = marker == "@@"
            if bare or marker.startswith("@@ "):
                i += 1
            elif codex and not hunks and marker.startswith((" ", "+", "-")):
                marker = "@@"
            else:
                break
            body = []
            while i < len(lines):
                line = lines[i]
                if line.startswith("--- ") and i+1 < len(lines) and lines[i+1].startswith("+++ b/"):
                    break
                if line == "" and codex:
                    line = " "
                if not line.startswith(("+", "-", " ")) and line != NO_NL:
                    break
                body.append(line)
                i += 1
            eof = i < len(lines) and lines[i] == EOF
            if eof:
                i += 1
            declaration = not any(line[0] in "+-" for line in body)
            if declaration and not (
                    wrapped and codex and not new and not needs_edit and name.endswith((".c", ".h"))
                    and bare and not has_numbered and not eof and body
                    and all(line.startswith(" ") for line in body)
                    and i < len(lines) and lines[i] == "@@"):
                raise ValueError(f"{name}: hunk has no changes. Use @@ function NAME before the edit.")
            if scope and (not bare or eof):
                raise ValueError(f"{name}: expected an unnumbered edit within the anchored function")
            before = sum(line[0] in " -" for line in body)
            after = sum(line[0] in " +" for line in body)
            numbered = RANGE.fullmatch(marker)
            if not new and source is None and (not numbered or check_positions):
                text = read(name)
                crlf = "\r\n" in text and text.count("\r\n") == text.count("\n")
                missing_lf = bool(text) and not text.endswith("\n")
                source = text.removesuffix("\n").split("\n") if text else []
            if declaration:
                scope = _declaration_scope(source, body, cursor, name)
                needs_edit = True  # Never silently skip a context-only hunk.
                continue
            if new:
                if before or hunks:
                    raise ValueError(f"{name}: new file requires only + lines")
                start = 0
            elif numbered:
                has_numbered = True
                start = int(numbered[1]) - int(before > 0)
                if start < cursor:
                    raise ValueError(f"{name}: overlapping or out-of-order hunks")
                if check_positions:
                    old = [line[1:] for line in body if line[0] in " -"]
                    # git apply otherwise relocates stale numbered hunks by
                    # searching for the same text elsewhere in the file.
                    if source[start:start+before] != old or not old:
                        raise ValueError(f"{name}: stale or missing numbered context")
                cursor = start + before
            else:
                if NO_NL in body:
                    raise ValueError(f"{name}: use numbered ranges with no-newline markers")
                repeat = 1
                if not scope and marker == "@@" and before and not eof:
                    # Count only consecutive identical replacements. Recheck
                    # each remaining suffix as the cursor advances.
                    j = i
                    width = 1 + len(body)
                    while lines[j:j+width] == ["@@", *body]:
                        repeat += 1
                        j += width
                if scope:
                    start, cursor, body = _scoped_edit(source, body, cursor, scope, name)
                    needs_edit = False
                else:
                    start, cursor, body = context_hunk(source, body, cursor, marker[3:], eof, name, repeat)
                if crlf:
                    body = [line + "\r" if line.startswith("+") and not line.endswith("\r") else line
                            for line in body]
                if cursor == len(source) and missing_lf:
                    if not before:
                        raise ValueError(f"{name}: include the final line as context when appending")
                    end = max(j for j, line in enumerate(body) if line[0] in " -")
                    if body[end].startswith(" ") and end < len(body)-1:
                        # Appending after a final unterminated context line needs a line break.
                        last = body[end][1:]
                        body[end:end+1] = ["-" + last, NO_NL, "+" + last]
                    else:
                        body.insert(end+1, NO_NL)
            # Compute counts from the body, independently for each file and hunk.
            left = start + int(before > 0)
            right = start + delta + int(after > 0)
            output.append(f"@@ -{left},{before} +{right},{after} @@")
            output.extend(body)
            delta += after - before
            hunks += 1
        if not hunks:
            raise ValueError(f"{name}: missing hunk, use @@ followed by context and +/- lines")
    if not names:
        raise ValueError("empty patch")
    return ("\n".join(output)+"\n").encode(), names
