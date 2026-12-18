import json
import os
import re
import time
from collections import Counter
from datetime import datetime, timezone
from typing import Callable

import httpx


# Redact before handing any response detail to a logger or terminal.
_SENSITIVE = (r"authorization|(?:set-)?cookie|(?:x[-_])?api[-_]?key|password|secret|"
              r"(?:access[-_]?|refresh[-_]?|id[-_]?)?token|encrypted_content|reasoning_content")


def http_error(response: httpx.Response, key: str) -> dict:
    def clean(text: str) -> str:
        text = text.replace(key, "[REDACTED]")
        text = re.sub(r"(?i)\b(?:bearer|basic)\s+[^\s,;\"']+|\bsk-[\w-]+", "[REDACTED]", text)
        text = re.sub(r"(?i)(https?://)[^/\s@]+@", r"\1[REDACTED]@", text)
        text = re.sub(r"(?im)\b((?:set-)?cookie\s*:)\s*[^\r\n]+", r"\1 [REDACTED]", text)
        return re.sub(rf"""(?i)\b({_SENSITIVE})["']?\s*[:=]\s*(?:"[^"]*"|'[^']*'|[^\s&,;]+)""",
                      r"\1=[REDACTED]", text)

    def redact(value):
        if isinstance(value, dict):
            return {clean(k): "[REDACTED]" if re.fullmatch(_SENSITIVE, k, re.I) else redact(v)
                    for k, v in value.items()}
        if isinstance(value, list):
            return [redact(v) for v in value]
        return clean(value) if isinstance(value, str) else value

    try:
        body = json.dumps(redact(response.json()), ensure_ascii=False)
    except (ValueError, RecursionError):
        body = clean(response.text)
    request_id = response.headers.get("x-request-id") or response.headers.get("request-id", "")
    return dict(status_code=response.status_code, request_id=clean(request_id)[:160],
                body=body[:8192], truncated=len(body) > 8192)


def error_preview(error: dict | str) -> str:
    if isinstance(error, str):
        return error
    body = " ".join(error["body"].split()) or "(empty response)"
    preview = body[:400] + ("…" if len(body) > 400 or error["truncated"] else "")
    request_id = f" · request ID {error['request_id']}" if error["request_id"] else ""
    line = f"HTTP {error['status_code']} · {preview}{request_id}"
    return "".join(c if c.isprintable() else " " for c in line)


class Model:
    def __init__(self, config: dict, system: str, user: str, log: Callable):
        self.cfg, self.log = config, log
        self.chat = config["api_type"] == "chat"
        if not self.chat and config["api_type"] != "responses":
            raise ValueError("unknown api_type")
        self.system = system
        self.history = [{"role": "user", "content": user}]
        self.usage = Counter(input=0, output=0, cached=0, reasoning=0, searches=0,
                             requests=0, responses=0, missing_usage=0)
        self.raw = None
        log("start", {"system": system, "user": user})

    def stats(self) -> dict:
        u = self.usage
        prices = self.cfg.get("prices", {})
        cost = None
        if not u["requests"]:
            cost = 0
        elif prices and u["responses"] and not u["missing_usage"]:
            try:
                cost = ((u["input"]-u["cached"])*prices["input"] +
                        u["cached"]*prices.get("cached", prices["input"]) +
                        u["output"]*prices["output"]) / 1e6
                if u["searches"]:
                    cost += u["searches"]*prices["web_search"]
            except KeyError:
                cost = None
        return dict(u, total=u["input"]+u["output"], cost=cost, model=self.cfg["model"])

    def request(self, tools: list[dict]) -> dict:
        cfg = self.cfg
        body = {"model": cfg["model"]}
        effort = cfg.get("reasoning_effort")
        if self.chat:
            endpoint = "/chat/completions"
            body["messages"] = [{"role": "system", "content": self.system}, *self.history]
            body["tools"] = [{"type": "function", "function": t} for t in tools]
            if effort:
                body["reasoning_effort"] = effort
        else:
            endpoint = "/responses"
            body.update(instructions=self.system, input=list(self.history), store=False,
                        tools=[t if "type" in t else dict(t, type="function", strict=False)
                               for t in tools])
            # The repair protocol uses the ordinary workspace tool loop.
            if effort:
                body["reasoning"] = {"effort": effort}
            if cfg.get("include_encrypted_reasoning", bool(effort)):
                body["include"] = ["reasoning.encrypted_content"]
        if "temperature" in cfg:
            body["temperature"] = cfg["temperature"]
        key = os.environ.get(cfg["api_key_env"])
        if not key or not cfg["model"] or not cfg["base_url"]:
            raise ValueError("missing API configuration")
        retries = cfg.get("max_retries", 2)
        if retries < 0:
            raise ValueError("max_retries must be non-negative")
        attempt = 0
        stop_at = os.environ.get("KERNELAGENT_STOP_AT", "")
        try:
            stop_deadline = datetime.fromisoformat(stop_at.replace("Z", "+00:00")) if stop_at else None
        except ValueError:
            stop_deadline = None
        while True:
            if stop_deadline is not None and datetime.now(timezone.utc) >= stop_deadline:
                raise RuntimeError("dispatch_deadline_reached")
            self.log("request", dict(turn=self.usage["responses"]+1, retry=attempt,
                                      retries=("until_stop" if stop_deadline else retries)))
            self.usage["requests"] += 1
            try:
                resp = httpx.post(cfg["base_url"].rstrip("/") + endpoint, json=body,
                                  headers={"Authorization": "Bearer " + key},
                                  timeout=cfg.get("request_timeout", 120))
                if resp.is_success:
                    return resp.json()
                self.log("request_error", http_error(resp, key))
                if any(marker in resp.text.lower() for marker in
                       ("content_filter", "content_policy_violation", "safety_violation", "safety_identifier_blocked")):
                    raise RuntimeError("safety_filter")
                if "context_length" in resp.text or "maximum context" in resp.text.lower():
                    raise RuntimeError("context_length_exceeded")
                error = f"http_{resp.status_code}"
                if resp.status_code not in (408, 429, 500, 502, 503, 504):
                    raise RuntimeError(error)
            except httpx.TransportError as exc:
                error = type(exc).__name__
                self.log("request_error", error)
            transient = error in {"http_502", "http_503"}
            if transient and stop_deadline and datetime.now(timezone.utc) < stop_deadline:
                attempt += 1
                time.sleep(min(2**min(attempt - 1, 3), 8))
                continue
            if attempt >= retries:
                raise RuntimeError(error)
            attempt += 1
            time.sleep(min(2**min(attempt - 1, 3), 8))

    def turn(self, tools: list[dict]) -> tuple[str, list[tuple[str, str, str]]]:
        d = self.raw = self.request(tools)
        u = d.get("usage") or {}
        prefix, suffix = ("prompt", "completion") if self.chat else ("input", "output")
        items = d.get("output") or []
        self.usage.update(responses=1, missing_usage=int(u.get(prefix+"_tokens") is None
                                                       or u.get(suffix+"_tokens") is None),
                          input=u.get(prefix+"_tokens") or 0, output=u.get(suffix+"_tokens") or 0,
                          cached=(u.get(prefix+"_tokens_details") or {}).get("cached_tokens") or 0,
                          reasoning=(u.get(suffix+"_tokens_details") or {}).get("reasoning_tokens") or 0,
                          searches=sum(i["type"] == "web_search_call" for i in items))
        self.log("response", d)
        if ((d.get("incomplete_details") or {}).get("reason") == "content_filter"
                or any(p.get("type") == "refusal" for i in items if i["type"] == "message"
                       for p in i["content"])):
            raise RuntimeError("model_refusal_or_content_filter")
        if d.get("error") or d.get("status") in ("failed", "incomplete", "cancelled"):
            raise RuntimeError((d.get("error") or {}).get("code") or "incomplete_response")
        if self.chat:
            choice = d["choices"][0]
            if choice.get("finish_reason") == "content_filter" or choice["message"].get("refusal"):
                raise RuntimeError("model_refusal_or_content_filter")
            if choice.get("finish_reason") == "length":
                raise RuntimeError("incomplete_response")
            msg = choice["message"]
            self.history.append(msg)
            calls = [(t["id"], t["function"]["name"], t["function"]["arguments"])
                     for t in msg.get("tool_calls") or []]
            return msg.get("content") or "", calls
        self.history.extend(items)
        calls = [(i["call_id"], i["name"], i["arguments"])
                 for i in items if i["type"] == "function_call"]
        content = [part["text"] for i in items if i["type"] == "message"
                   for part in i["content"] if part["type"] == "output_text"]
        return "\n".join(content), calls

    def reply(self, call_id: str, result: dict) -> None:
        output = json.dumps(result, ensure_ascii=False)
        if self.chat:
            self.history.append(dict(role="tool", tool_call_id=call_id, content=output))
        else:
            self.history.append(dict(type="function_call_output", call_id=call_id, output=output))
