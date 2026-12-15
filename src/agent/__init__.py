"""Run a single repair in a disposable source tree."""
import tempfile
from pathlib import Path

from .core import repair
from .model import Model
from .workspace import Workspace


def run(model: Model, repository: Path, target: str, *, max_duration: float = 1800,
        sandbox: dict | None = None) -> tuple[dict, str]:
    if max_duration <= 0:
        raise ValueError("max_duration must be positive")
    with tempfile.TemporaryDirectory(prefix="kernelagent-") as tmp:
        ws = Workspace(Path(tmp), repository, target, sandbox)
        session = repair(ws, model, max_duration, model.log)
        patch, stats = ws.export()
        return session | stats, patch
