import os
import selectors
import subprocess
import time
from threading import Event
from pathlib import Path


def run(argv: list[str], cwd: Path, timeout: float, limit: int,
        data: bytes | None = None, *, extra_env: dict | None = None,
        stop: Event | None = None) -> dict:
    start = time.monotonic()
    env = dict(PATH="/usr/bin:/bin", HOME="/nonexistent", LC_ALL="C",
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null",
               GIT_NO_REPLACE_OBJECTS="1", GIT_ALLOW_PROTOCOL="")
    env.update(extra_env or {})
    out, err = bytearray(), bytearray()
    truncated = expired = False
    with subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          start_new_session=True) as proc, selectors.DefaultSelector() as sel:
        sel.register(proc.stdout, selectors.EVENT_READ, out)
        sel.register(proc.stderr, selectors.EVENT_READ, err)
        if data:
            sel.register(proc.stdin, selectors.EVENT_WRITE)
        else:
            proc.stdin.close()
        try:
            while sel.get_map():
                remaining = start + timeout - time.monotonic()
                if remaining <= 0 or (stop and stop.is_set()):
                    raise subprocess.TimeoutExpired(argv, timeout)
                for key, _ in sel.select(min(remaining, 0.1) if stop else remaining):
                    if key.fileobj is proc.stdin:
                        try:
                            data = data[os.write(key.fd, data[:4096]):]
                        except BrokenPipeError:
                            data = b""
                        if not data:
                            sel.unregister(key.fd)
                            proc.stdin.close()
                        continue
                    chunk = os.read(key.fd, 32768)
                    if not chunk:
                        sel.unregister(key.fd)
                        continue
                    room = limit - len(out) - len(err)
                    key.data.extend(chunk[:room])
                    truncated |= len(chunk) > room
            proc.wait(timeout=max(0, start + timeout - time.monotonic()))
        except subprocess.TimeoutExpired:
            expired = True
        finally:
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, 9)
                except ProcessLookupError:
                    pass
                proc.wait()
    return dict(exit_code=124 if expired else proc.returncode,
                stdout=out.decode(errors="replace"), stderr=err.decode(errors="replace"),
                execution_time=time.monotonic() - start, truncated=truncated, timed_out=expired)


