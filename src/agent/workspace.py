"""Real checkout, private host metadata and isolated Bash commands."""
import re
import time
from pathlib import Path
from threading import Event

from .history import EXCLUDE, TREE, safe, service
from .patching import normalize
from .process import run
from .sandbox import limited, sandbox, tools


def checked(result: dict) -> str:
    if result["exit_code"] or result["truncated"]:
        raise ValueError(result["stderr"] or "git timeout or output limit")
    return result["stdout"]


class Workspace:
    def __init__(self, root: Path, repository: Path, target: str, limits: dict | None = None):
        if not re.fullmatch("[a-f0-9]{40}", target):
            raise ValueError("full target SHA required")
        self.root, self.target = root.resolve(), target
        self.limits = limits or {}
        self.tree = self.root/"source"
        self.tree.mkdir()
        objects = (repository / ".git" if (repository / ".git").is_dir() else repository) / "objects"
        if not objects.is_dir() or ":" in str(objects.resolve()):
            raise ValueError("local Git repository required")
        self.objects_env = {"GIT_ALTERNATE_OBJECT_DIRECTORIES": str(objects.resolve())}
        self.git("init", "--quiet", "--template=")
        self.git("read-tree", target)
        self.git("rm", "--cached", "--ignore-unmatch", "-q", "-r", "--",
                 *(p.replace("exclude,", "") for p in EXCLUDE))
        self.git("--work-tree="+str(self.tree), "checkout-index", "-a", "-u")

    def git(self, *args: str) -> str:
        # Kernel source diffs can take several minutes when several isolated
        # workers share the same object database. This is an execution limit,
        # not a context or history budget.
        return checked(run(["git", *args], self.root, 900, 16_000_000, extra_env=self.objects_env))

    def patch_git(self, *args: str, data: bytes) -> str:
        argv = sandbox(self.limits) + ["--bind", str(self.tree), TREE, "--chdir", TREE,
                                       "--setenv", "GIT_DIR", "/tmp/index.git"]
        # Use a fresh repository to avoid reading any configuration from the writable tree.
        argv += limited(self.limits) + ["bash", "-ec",
            'git init -q --bare --template= /tmp/index.git; '
            'exec git --work-tree=. "$@"', "patch", *args]
        return checked(run(argv, self.root, 30, 65536, data))

    def read_patch_source(self, name: str) -> str:
        # Resolve every component inside the namespace, including edits made by Bash.
        argv = sandbox(self.limits) + ["--ro-bind", str(self.tree), TREE, "--chdir", TREE]
        argv += limited(self.limits) + ["python3", "-I", "-c", """
from pathlib import Path
import sys
path = Path(sys.argv[1])
if any(p.is_symlink() for p in (path, *path.parents)) or not path.is_file():
    sys.exit("expected an existing regular file without symlinks")
sys.stdout.buffer.write(path.read_bytes())
""", name]
        result = run(argv, self.root, 15, 16_000_000)
        if result["exit_code"] or result["truncated"]:
            raise ValueError(f"{name}: {result['stderr'].strip() or 'file read limit exceeded'}")
        return result["stdout"]

    def apply_patch(self, patch: str) -> dict:
        data, names = normalize(patch, self.read_patch_source)
        for name in names:
            if self.git("ls-files", "-s", "--", ":(literal)" + name).startswith(("120000", "160000")):
                raise ValueError("regular files only")
        flags = ["apply", "--unidiff-zero", "--whitespace=nowarn"]
        parsed = self.patch_git(*flags, "--numstat", "-z", "-", data=data)
        if [row.split("\t", 2)[-1] for row in parsed.split("\0") if row] != names:
            raise ValueError("ambiguous patch paths")
        self.patch_git(*flags, "-", data=data)
        return {"edited": names}

    def diff(self, flags: list[str], paths: list[str], timeout: float,
             stop: Event | None = None) -> dict:
        # Only this fixed Git command can see the object database. Never run agent code here.
        argv = sandbox(self.limits) + [
            "--ro-bind", str(self.tree), TREE, "--chdir", TREE,
            "--ro-bind", str(self.root/".git"), "/metadata",
            "--ro-bind", self.objects_env["GIT_ALTERNATE_OBJECT_DIRECTORIES"], "/objects",
            "--setenv", "GIT_DIR", "/metadata", "--setenv", "GIT_WORK_TREE", TREE,
            "--setenv", "GIT_INDEX_FILE", "/tmp/index",
            "--setenv", "GIT_OBJECT_DIRECTORY", "/tmp/new",
            "--setenv", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "/objects",
            "--setenv", "GIT_CONFIG_COUNT", "1", "--setenv", "GIT_CONFIG_KEY_0", "core.hooksPath",
            "--setenv", "GIT_CONFIG_VALUE_0", "/dev/null",
            *limited(self.limits), "bash", "-ec",
            'mkdir /tmp/new; cp /metadata/index /tmp/index; '
            'git -c core.packedGitWindowSize=32m add -A -- .; exec git -c core.packedGitWindowSize=32m diff --cached --no-ext-diff --no-textconv '
            '--no-renames "$@"', "diff", *flags, self.target, "--", *paths, *EXCLUDE]
        return run(argv, self.root, timeout, 16_000_000, stop=stop)

    def export(self) -> tuple[str, dict]:
        combined = checked(self.diff(["--numstat", "--patch"], [], 900))
        stats, _, patch = combined.partition("\n\n")
        if combined and not patch.startswith("diff --git "):
            raise ValueError("unexpected git diff output")
        rows = [line.split("\t", 2) for line in stats.splitlines()]
        if any(r[0] == "-" for r in rows):
            raise ValueError("binary changes unsupported")
        return patch, dict(files=[r[2] for r in rows], files_changed=len(rows),
                           additions=sum(int(r[0]) for r in rows), deletions=sum(int(r[1]) for r in rows))

    def execute(self, command: str, working_directory: str = ".", timeout: float = 15,
                max_output_length: int = 16000) -> dict:
        start = time.monotonic()
        try:
            if not 0 < timeout <= 60 or not 1 <= max_output_length <= 100000:
                raise ValueError("timeout 0..60 seconds, output 1..100000 bytes")
            # The tool description names the virtual root. Accept its exact
            # spelling, without allowing arbitrary absolute paths or "..".
            if not isinstance(working_directory, str):
                raise ValueError("working_directory must be a path")
            relative = "." if working_directory == TREE else working_directory.removeprefix(TREE + "/")
            cwd = str(Path(TREE) / safe(relative))
            with service(self, timeout) as channel:
                argv = sandbox(self.limits) + tools(self.root) + [
                    "--bind", str(self.tree), TREE, "--chdir", cwd,
                    "--ro-bind", str(channel), "/tools/history.sock"]
                argv += limited(self.limits) + ["bash", "--noprofile", "--norc", "-c", command]
                return run(argv, self.root, timeout - (time.monotonic()-start), max_output_length)
        except (ValueError, TypeError, OSError) as exc:
            return dict(exit_code=2, stdout="", stderr=str(exc), truncated=False,
                        timed_out=False, execution_time=time.monotonic()-start)
