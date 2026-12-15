import os
import re


def model_config(settings: dict) -> dict:
    cfg = settings.copy()
    if "api_key" in cfg:
        raise ValueError("use api_key_env")
    for field in ("base_url", "model", "reasoning_effort"):
        match = re.fullmatch(r"\$\{(\w+)\}", cfg.get(field, ""))
        if match:
            cfg[field] = os.getenv(match[1], "")
    return cfg
