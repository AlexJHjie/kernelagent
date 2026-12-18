"""Run a single repair in a disposable source tree."""
import tempfile
from pathlib import Path

from . import refinement
from .core import repair
from .model import Model
from .operation_audit import audit
from .scope_checks import preserved
from .workspace import Workspace


def run(model: Model, repository: Path, target: str, *, max_duration: float = 1800,
        sandbox: dict | None = None, mechanisms: tuple[str, ...] = (),
        draft: str | None = None) -> tuple[dict, str]:
    if max_duration <= 0:
        raise ValueError("max_duration must be positive")
    kind = refinement.mode(mechanisms)
    if (kind and draft is None) or (not kind and draft is not None):
        raise ValueError("provide a draft only and always for draft refinement")
    with tempfile.TemporaryDirectory(prefix="kernelagent-") as tmp:
        ws = Workspace(Path(tmp), repository, target, sandbox)
        record = None
        if kind:
            record = refinement.prepare(ws, model, kind, draft)
            # Source and history evidence has already been combined into one
            # plan. The model now edits the applied H0 tree directly in the
            # ordinary tool loop. There is no intermediate review phase.
        session = repair(ws, model, max_duration, model.log)
        patch, stats = ws.export()
        if record:
            sources = {}
            guards = record["history"].get("preserve_sites", ())
            sites = list(guards)
            for operation in record["repair_plan"]["operations"]:
                post = operation.get("read_only_postcheck")
                if isinstance(post, dict):
                    sites.extend(post.get("sites", ()))
            for site in sites:
                path = site["file"]
                if path not in sources:
                    try:
                        sources[path] = ws.read_patch_source(path)
                    except (ValueError, OSError):
                        sources[path] = None
            record["preservation_audit"] = preserved(guards, sources)
            record["operation_audit"] = audit(record["repair_plan"], sources, final_diff=patch)
            record["model_tool_calls"] = session.get("tool_calls", 0)
            record["tool_errors"] = session.get("tool_errors", 0)
            session["refinement"] = dict(record, changed=patch != draft)
        return session | stats, patch
