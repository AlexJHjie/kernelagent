import os
import re

from .refinement import INSTRUCTIONS, mode


def model_config(settings: dict) -> dict:
    cfg = settings.copy()
    if "api_key" in cfg:
        raise ValueError("use api_key_env")
    for field in ("base_url", "model", "reasoning_effort"):
        match = re.fullmatch(r"\$\{(\w+)\}", cfg.get(field, ""))
        if match:
            cfg[field] = os.getenv(match[1], "")
    return cfg


def mechanisms(settings: dict) -> tuple[str, ...]:
    names = settings.get("mechanisms", [])
    if not isinstance(names, list):
        raise ValueError("mechanisms must be a list")
    mode(names)
    return tuple(names)


def system_prompt(base: str, enabled: tuple[str, ...]) -> str:
    for name in enabled:
        base = base.rstrip() + "\n\n" + INSTRUCTIONS[name] + "\n"
    return base
