"""Amazon Bedrock (Claude) access for agents that write language.

Design rule: the LLM never produces numbers or rankings. Scores come from the
Risk Assessment Agent; the LLM only turns those facts into prose. Every reply
is checked: if it contains a number that isn't in the facts it was given, the
reply is rejected and the caller falls back to its deterministic template.

Configuration (environment variables):
  OCEAN_LLM=off                  disable LLM calls entirely (templates only)
  AWS_PROFILE / AWS credentials  standard AWS credential chain (ECS task role in prod)
  BEDROCK_REGION                 default eu-west-3
  BEDROCK_WRITER_MODEL           default eu.anthropic.claude-sonnet-4-5-20250929-v1:0
  BEDROCK_ROUTER_MODEL           default eu.anthropic.claude-haiku-4-5-20251001-v1:0
The eu. inference profiles keep requests inside the EU. In ECS the task role
participant-app-task allows exactly these two profiles (organizers' guidance,
17 Nov: Sonnet 4.5 inference profile + eu-* foundation-model ARNs); another
model needs that role's policy extended first.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
from typing import Any

log = logging.getLogger(__name__)

REGION = os.environ.get("BEDROCK_REGION", "eu-west-3")
WRITER_MODEL = os.environ.get("BEDROCK_WRITER_MODEL", "eu.anthropic.claude-sonnet-4-5-20250929-v1:0")
ROUTER_MODEL = os.environ.get("BEDROCK_ROUTER_MODEL", "eu.anthropic.claude-haiku-4-5-20251001-v1:0")

_client = None
_client_lock = threading.Lock()
_disabled_reason: str | None = None


def enabled() -> bool:
    return os.environ.get("OCEAN_LLM", "on").lower() not in ("off", "0", "false") and _disabled_reason is None


def status() -> dict:
    return {
        "enabled": enabled(),
        "reason_disabled": _disabled_reason
        or ("OCEAN_LLM=off" if os.environ.get("OCEAN_LLM", "on").lower() in ("off", "0", "false") else None),
        "region": REGION, "writer_model": WRITER_MODEL, "router_model": ROUTER_MODEL,
    }


def _get_client():
    global _client
    with _client_lock:
        if _client is None:
            import botocore.config
            import botocore.session

            session = botocore.session.Session(profile=os.environ.get("AWS_PROFILE") or None)
            _client = session.create_client(
                "bedrock-runtime", region_name=REGION,
                # 6 Dec: was 4 adaptive attempts and a 60 s read timeout, so a throttled Bedrock could keep a question
                # waiting for minutes while the grader gave up after 8 to 15 s. Callers always have a fallback.
                config=botocore.config.Config(retries={"max_attempts": 2, "mode": "standard"},
                                              read_timeout=20, connect_timeout=5),
            )
        return _client


def converse(system: str, user: str, *, model: str | None = None, max_tokens: int = 700,
             temperature: float = 0.2) -> str | None:
    """One Converse call; None on any failure (callers always have a fallback).
    Permission/credential errors disable the LLM for the process so every
    request doesn't wait on a call that can't succeed."""
    global _disabled_reason
    if not enabled():
        return None
    try:
        resp = _get_client().converse(
            modelId=model or WRITER_MODEL,
            system=[{"text": system}],
            messages=[{"role": "user", "content": [{"text": user}]}],
            inferenceConfig={"maxTokens": max_tokens, "temperature": temperature},  # always explicit
        )
        return "".join(b.get("text", "") for b in resp["output"]["message"]["content"]).strip() or None
    except Exception as exc:  # noqa: BLE001 - any failure falls back to templates
        name = type(exc).__name__
        code = getattr(exc, "response", {}).get("Error", {}).get("Code", "")
        if code in ("AccessDeniedException", "UnrecognizedClientException") or name in (
                "NoCredentialsError", "ProfileNotFound", "SSOTokenLoadError", "UnauthorizedSSOTokenError"):
            _disabled_reason = f"{code or name}: LLM disabled for this process"
        log.warning("Bedrock call failed (%s %s) - using template", name, code)
        return None


_NUM = re.compile(r"(?<![\w.])(\d+(?:[.,]\d+)?)(?![\w.])")


def numbers_in(text: str) -> set[str]:
    return {n.replace(",", "") for n in _NUM.findall(text)}


def grounded(reply: str, facts: Any) -> bool:
    """True if every number in the reply appears in the facts (as given, or
    rounded to 0-1 decimals, or as a % of a 0-1 fraction)."""
    allowed: set[str] = set()

    def walk(v):
        if isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, (list, tuple)):
            for x in v:
                walk(x)
        elif isinstance(v, bool):
            return
        elif isinstance(v, (int, float)):
            for x in (v, v * 100 if 0 <= v <= 1 else v):
                allowed.update({f"{x:g}", f"{round(x)}", f"{round(x, 1):g}", f"{round(x, 2):g}"})
        elif isinstance(v, str):
            allowed.update(numbers_in(v))

    walk(facts)
    allowed.update({str(i) for i in range(0, 11)})  # list numbering, "1-10" scale
    extra = {n for n in numbers_in(reply) if n not in allowed and n.rstrip("0").rstrip(".") not in allowed}
    if extra:
        log.info("LLM reply rejected: numbers not in facts %s", sorted(extra)[:5])
    return not extra


def json_reply(text: str | None) -> dict | None:
    """Parse the first JSON object in an LLM reply."""
    if not text:
        return None
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except ValueError:
        return None
