import json
import signal
from typing import Callable

from .model import Model
from .workspace import Workspace


def tool(name: str, description: str, fields: dict, optional: tuple = ()) -> dict:
    properties = {k: ({"type": v} if v != "array" else {"type": v, "items": {"type":"string"}})
                  for k, v in fields.items()}
    return dict(name=name, description=description,
                parameters=dict(type="object", properties=properties, additionalProperties=False,
                                required=[k for k in fields if k not in optional]))


TOOLS = [
    tool("exec", "Inspect the source tree with Bash. Use pipes, grep, rg and Python. Make edits with apply_patch. "
         "No network. git diff [--stat or --check] [-- paths] compares current edits. History only: "
         "git log [-N] [-p] [--oneline] [-- paths], git show [HEAD~N or ancestor SHA] [-- paths], "
         "git blame [-L start,end] path. Set working_directory to '.' at the source root or a relative subdirectory. "
         "Timeout seconds <=60, max 100000 bytes.",
         dict(command="string", working_directory="string", timeout="number", max_output_length="integer"),
         ("working_directory", "timeout", "max_output_length")),
    tool("apply_patch", "Edit one or more files relative to the workspace root. Use *** Begin Patch, "
         "*** Update File: path, @@ (no numbers needed), changes, *** End Patch on separate lines. "
         "Prefix context with a space, removals with -, additions with +. Include unique context. "
         "Use @@ function NAME to scope an ambiguous hunk to a single C function definition. "
         "Use *** Add File: path with + lines for new files. Also accepts unified diff.", dict(patch="string")),
    tool("finish", "End this session and export current edits.",
         dict(generated="boolean", cause="string", fix="string", files="array", uncertainties="string")),
]


class Deadline(BaseException):
    pass


def alarm(*_) -> None:
    raise Deadline()


def repair(ws: Workspace, model: Model, max_duration: float, log: Callable) -> dict:
    result = dict(turns=0, tool_calls=0, tool_errors=0, final=None)
    previous = signal.signal(signal.SIGALRM, alarm)
    signal.setitimer(signal.ITIMER_REAL, max_duration)
    try:
        log("tools", TOOLS)
        while True:
            result["turns"] += 1
            text, calls = model.turn(TOOLS)
            if not calls:
                if not text.strip():
                    raise ValueError("empty response")
                return dict(result, termination="final_text", final={"text": text})
            for call_id, name, raw in calls:
                result["tool_calls"] += 1
                log("call", dict(id=call_id, name=name, arguments=raw))
                try:
                    args = json.loads(raw) if isinstance(raw, str) else raw
                    if not isinstance(args, dict):
                        raise ValueError("object required")
                    if name == "finish":
                        fields = TOOLS[-1]["parameters"]["properties"]
                        if (set(args) != set(fields) or type(args["generated"]) is not bool
                            or not isinstance(args["files"], list)
                            or not all(isinstance(x, str) for x in args["files"])
                            or not all(isinstance(args[k], str) for k in ("cause","fix","uncertainties"))):
                            raise ValueError("invalid finish arguments")
                        log("result", dict(id=call_id, result=args))
                        return dict(result, termination="finish", final=args)
                    if name == "exec":
                        if "patch" in args:
                            raise ValueError("Use apply_patch with patch, or exec with command")
                        output = ws.execute(**args)
                    elif name == "apply_patch":
                        output = ws.apply_patch(**args)
                    else:
                        raise ValueError("unknown tool")
                except (TypeError, ValueError, IndexError, AttributeError) as exc:
                    result["tool_errors"] += 1
                    output = {"error": str(exc)}
                log("result", dict(id=call_id, result=output))
                model.reply(call_id, output)
    except Deadline:
        return dict(result, termination="max_duration")
    except Exception as exc:
        return dict(result, termination="agent_error", error=f"{type(exc).__name__}: {exc}")
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
