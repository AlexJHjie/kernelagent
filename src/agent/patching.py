"""Translate context edits to one Git patch before touching the working tree."""
import re
from collections.abc import Callable

from .history import TREE, safe

BEGIN = "*** Begin Patch"
END = "*** End Patch"
EOF = "*** End of File"
ADD = "*** Add File: "
UPDATE = "*** Update File: "
NO_NL = r"\ No newline at end of file"
RANGE = re.compile(r"@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@.*")


def locate(source: list[str], pattern: list[str], start: int, eof: bool, name: str) -> int:
    """Try exact, then rstrip, then strip. Reject ambiguity at each stage."""
    last = len(source) - len(pattern)
    for trim in (lambda text: text, str.rstrip, str.strip):
        wanted = [trim(line) for line in pattern]
        match = None
        for pos in range(max(start, last) if eof else start, last + 1):
            if trim(source[pos]) != wanted[0]:
                continue
            if all(trim(source[pos+i]) == value for i, value in enumerate(wanted)):
                if match is not None:
                    raise ValueError(f"{name}: ambiguous context, add surrounding lines or an @@ anchor")
                match = pos
        if match is not None:
            return match
    raise ValueError(f"{name}: context not found, re-read the current file")


def context_hunk(source: list[str], body: list[str], cursor: int, anchor: str,
                 eof: bool, name: str) -> tuple[int, int, list[str]]:
    if anchor:
        cursor = locate(source, [anchor], cursor, False, name) + 1
    old = [line[1:] for line in body if line[0] in " -"]
    start = locate(source, old, cursor, eof, name) if old else len(source)
    pos = start
    exact = []
    for line in body:
        if line[0] == "+":
            exact.append(line)
        else:
            exact.append(line[0] + source[pos])
            pos += 1
    return start, pos, exact


def normalize(patch: str, read: Callable[[str], str]) -> tuple[bytes, list[str]]:
    """Accept Codex add/update blocks, plain unified diffs and unnumbered @@ hunks."""
    if not isinstance(patch, str) or "\x00" in patch:
        raise ValueError("expected a text patch")
    # Keep CR bytes in unified diff bodies produced by Git for CRLF files.
    if patch.lstrip("\r\n").partition("\n")[0].endswith("\r"):
        patch = patch.replace("\r\n", "\n")
    lines = patch.strip("\n").split("\n")
    if lines[0] == BEGIN:
        if lines[-1] != END:
            raise ValueError("missing *** End Patch")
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
        while i < len(lines):
            marker = lines[i]
            if marker == "@@" or marker.startswith("@@ "):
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
            if not any(line[0] in "+-" for line in body):
                raise ValueError(f"{name}: hunk has no changes")
            before = sum(line[0] in " -" for line in body)
            after = sum(line[0] in " +" for line in body)
            numbered = RANGE.fullmatch(marker)
            if new:
                if before or hunks:
                    raise ValueError(f"{name}: new file requires only + lines")
                start = 0
            elif numbered:
                start = int(numbered[1]) - int(before > 0)
                if start < cursor:
                    raise ValueError(f"{name}: overlapping or out-of-order hunks")
                cursor = start + before
            else:
                if NO_NL in body:
                    raise ValueError(f"{name}: use numbered ranges with no-newline markers")
                if source is None:
                    text = read(name)
                    crlf = "\r\n" in text and text.count("\r\n") == text.count("\n")
                    missing_lf = bool(text) and not text.endswith("\n")
                    source = text.removesuffix("\n").split("\n") if text else []
                start, cursor, body = context_hunk(source, body, cursor, marker[3:], eof, name)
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
