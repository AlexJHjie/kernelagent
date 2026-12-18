"""Case-local, read-only Git RPC. No shell or client-specified Git options."""
import json
import re
import socket
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from .process import run

TREE = "/workspace/linux"
EXCLUDE = [":(exclude,glob,icase)**/.env*", ":(exclude,glob,icase)**/.env*/**",
           ":(exclude,glob,icase)**/patch_reviewer.py"]


def safe(path: str) -> str:
    if path.startswith("/") or any(
        x == ".." or x.lower() in {".git", "patch_reviewer.py"} or x.lower().startswith(".env")
        or any(ord(c) < 32 for c in x) for x in path.split("/")
    ):
        raise ValueError("outside allowed source paths")
    return str(Path(path))


def query(ws, cwd: str, args: list[str], deadline: float, stop: threading.Event) -> dict:
    if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        raise ValueError("expected Git arguments")
    base = Path(cwd).relative_to(TREE)
    safe(str(base))
    op, *args = args
    flags = []
    allowed = {"log": r"-p|--oneline|--stat|--name-only|-\d{1,3}",
               "show": r"--oneline|--stat|--name-only",
               "diff": r"--stat|--name-only|--check", "blame": r"-L"}
    if op not in allowed:
        raise ValueError("supported: log, show, blame, diff")
    while args and re.fullmatch(allowed[op], args[0]):
        flags.append(args.pop(0))
        if flags[-1] == "-L":
            if not args or not re.fullmatch(r"\d+,\d+", args[0]):
                raise ValueError("use -L start,end")
            flags.append(args.pop(0))

    def git(*cmd):
        return run(["git", *cmd], ws.root, deadline-time.monotonic(), 2_000_000,
                   extra_env=ws.objects_env, stop=stop)

    rev = ws.target
    if op == "show" and args and args[0] != "--":
        key = args.pop(0)
        if re.fullmatch(r"HEAD(?:~\d{1,5}|\^{1,5})?", key):
            rev += key[4:]
        elif re.fullmatch(r"[a-f0-9]{7,40}", key):
            match = git("rev-parse", "--verify", key + "^{commit}")
            oid = match["stdout"].strip()
            if (match["exit_code"] or not re.fullmatch("[a-f0-9]{40}", oid)
                    or git("merge-base", "--is-ancestor", oid, ws.target)["exit_code"]):
                raise ValueError("commit unavailable for this case")
            rev = oid
        else:
            raise ValueError("use HEAD, HEAD~N or an ancestor commit ID")
    if args[:1] == ["--"]:
        args.pop(0)
    elif any(a.startswith("-") for a in args):
        raise ValueError("unsupported Git flag")
    paths = [safe(str(base / safe(p))) for p in args]
    if op == "blame":
        name, = paths
        return git("--literal-pathspecs", "blame", *flags, rev, "--", name)
    specs = [":(literal)" + p for p in paths if p != "."]
    if op == "diff":
        return ws.diff(flags, specs, deadline-time.monotonic(), stop=stop)
    return git(op, "--no-decorate", "--no-notes", "--no-ext-diff", "--no-textconv",
               *(["-20"] if op == "log" else []), *flags, rev, "--", *specs, *EXCLUDE)


@contextmanager
def service(ws, timeout: float):
    """One sequential socket worker per exec, bounded by the command deadline."""
    deadline = time.monotonic()+timeout
    path = ws.root/"history.sock"
    stop = threading.Event()
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(path))
        server.listen(8)
        server.settimeout(0.1)

        def serve():
            while not stop.is_set() and time.monotonic() < deadline:
                try:
                    conn, _ = server.accept()
                except TimeoutError:
                    continue
                with conn:
                    conn.settimeout(0.5)
                    try:
                        payload = bytearray()
                        while not stop.is_set() and time.monotonic() < deadline:
                            chunk = conn.recv(16384 - len(payload))
                            payload.extend(chunk)
                            if not chunk or b"\n" in chunk:
                                break
                        request = json.loads(payload)
                        cwd, args = request
                        reply = query(ws, cwd, args, deadline, stop)
                    except (ValueError, TypeError, IndexError, OSError, RecursionError):
                        reply = dict(exit_code=2, stdout="", stderr="Git request denied or invalid\n")
                    try:
                        conn.sendall(json.dumps(reply).encode() + b"\n")
                    except OSError:
                        pass

        worker = threading.Thread(target=serve, daemon=True)
        worker.start()
        try:
            yield path
        finally:
            stop.set()
            with socket.socket(socket.AF_UNIX) as wake:
                wake.settimeout(0.01)
                try:
                    wake.connect(str(path))
                except OSError:
                    pass
            worker.join()
            path.unlink(missing_ok=True)
