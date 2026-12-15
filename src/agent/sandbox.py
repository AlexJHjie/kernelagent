"""Build isolated Linux commands using only explicit mounts and environment."""
import shutil
import tempfile
from pathlib import Path

from .process import run

DEFAULTS = {"memory_mb": 2048, "processes": 128, "file_mb": 64}


def sandbox(limits: dict) -> list[str]:
    settings = DEFAULTS | limits
    if any(type(v) is not int or v < 1 for v in settings.values()):
        raise ValueError("positive integer sandbox limits required")
    argv = ["/usr/bin/bwrap", "--unshare-all", "--unshare-user", "--unshare-net",
            "--die-with-parent", "--new-session", "--cap-drop", "ALL",
            "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
            "--setenv", "HOME", "/tmp", "--setenv", "LC_ALL", "C.UTF-8",
            "--setenv", "PATH", "/tools:/usr/bin:/bin"]
    for name in ("/usr/bin", "/usr/lib", "/usr/lib64", "/usr/share"):
        if Path(name).exists():
            argv += ["--ro-bind", name, name]
    for name in ("bin", "lib", "lib64"):
        argv += ["--symlink", "usr/"+name, "/"+name]
    return argv


def limited(limits: dict) -> list[str]:
    cfg = DEFAULTS | limits
    return ["--", "/usr/bin/prlimit", f"--as={cfg['memory_mb']*1048576}",
            f"--nproc={cfg['processes']}", f"--fsize={cfg['file_mb']*1048576}",
            "--core=0", "--nofile=512", "--"]


def tools(root: Path) -> list[str]:
    # Wheel installers can strip executable bits from Python modules.
    client = root / "git-client"
    if not client.exists():
        shutil.copyfile(Path(__file__).with_name("git_client.py"), client)
        client.chmod(0o500)
    argv = ["--ro-bind", str(client), "/tools/git"]
    awk = Path("/usr/bin/awk")
    if awk.exists():
        argv += ["--ro-bind", str(awk.resolve()), "/tools/awk"]
    rg = shutil.which("rg")
    if rg:
        argv += ["--ro-bind", str(Path(rg).resolve()), "/tools/rg"]
    return argv


def check(limits: dict) -> None:
    with tempfile.TemporaryDirectory(prefix="kernelagent-check-") as tmp:
        argv = sandbox(limits) + tools(Path(tmp)) + limited(limits)
        result = run(argv + ["bash", "-c", "test -x /tools/git && test -x /usr/bin/python3 && command -v rg awk >/dev/null"],
                     Path("/"), 10, 4096)
    if result["exit_code"]:
        raise RuntimeError("Bubblewrap unavailable: " + (result["stderr"] or "missing sandbox tools"))
