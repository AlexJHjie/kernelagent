"""Run a single repair in a disposable source tree."""
import tempfile
from pathlib import Path

from . import feedback, refinement
from .core import repair
from .model import Model
from .workspace import Workspace


def run(model: Model, repository: Path, target: str, *, max_duration: float = 1800,
        sandbox: dict | None = None, mechanisms: tuple[str, ...] = (),
        draft: str | None = None) -> tuple[dict, str]:
    if max_duration <= 0:
        raise ValueError("max_duration must be positive")
    kind = refinement.mode(mechanisms)
    if (kind and not draft) or (not kind and draft is not None):
        raise ValueError("provide a draft only and always for draft refinement")
    with tempfile.TemporaryDirectory(prefix="kernelagent-") as tmp:
        ws = Workspace(Path(tmp), repository, target, sandbox)
        record = None
        if kind:
            record = refinement.prepare(ws, model, kind, draft)
            session = feedback.revise(ws, model, record, draft)
        else:
            session = repair(ws, model, max_duration, model.log)
        patch, stats = ws.export()
        if record:
            session["refinement"] = dict(record, changed=patch != draft)
        return session | stats, patch
