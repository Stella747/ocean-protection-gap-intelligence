"""Thin Bedrock Converse client (spec knowledge-and-agent, task 3.2).

`boto3` is imported only when a client is first built, so with the agent off (or
boto3 not installed) nothing here runs at import or request time. Credentials come
from the standard AWS credential chain; nothing is read from the repository.

Every failure is raised as AgentUnavailable with a short `reason` that the chat
reports as `fallback_reason`: unavailable, access_denied, throttled, timeout, error.
"""
from __future__ import annotations

import logging
from functools import lru_cache

logger = logging.getLogger(__name__)


class AgentUnavailable(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@lru_cache(maxsize=4)
def get_client(region: str, timeout_seconds: float):
    try:
        import boto3  # noqa: PLC0415 - lazy on purpose
        from botocore.config import Config  # noqa: PLC0415
    except ImportError as exc:
        raise AgentUnavailable("unavailable") from exc
    config = Config(region_name=region, connect_timeout=min(5, timeout_seconds), read_timeout=timeout_seconds,
                    retries={"max_attempts": 1, "mode": "standard"})  # one try: a slow model falls back to the rules at once
    try:
        return boto3.client("bedrock-runtime", config=config)
    except Exception as exc:  # noqa: BLE001 - missing credential provider, bad profile, no credentials
        reason = "access_denied" if "redential" in type(exc).__name__ else "unavailable"
        logger.warning("bedrock client could not be built: %s (%s)", reason, type(exc).__name__)
        raise AgentUnavailable(reason) from exc


def _reason(exc: Exception) -> str:
    name = type(exc).__name__
    code = ((getattr(exc, "response", None) or {}).get("Error") or {}).get("Code", "")
    if code in ("AccessDeniedException", "UnrecognizedClientException", "ExpiredTokenException") or "Credentials" in name:
        return "access_denied"
    if code in ("ThrottlingException", "TooManyRequestsException", "ServiceQuotaExceededException"):
        return "throttled"
    if "Timeout" in name or code in ("ModelTimeoutException",):
        return "timeout"
    return "error"


def converse(client, cfg: dict, system: str, messages: list[dict], tools: list[dict]) -> dict:
    """One Converse call. `tools` are Converse toolSpec dicts."""
    request = {
        "modelId": cfg["model_id"],
        "system": [{"text": system}],
        "messages": messages,
        "inferenceConfig": {"temperature": cfg["temperature"], "maxTokens": cfg["max_output_tokens"]},
    }
    if tools:
        request["toolConfig"] = {"tools": [{"toolSpec": t} for t in tools]}
    try:
        return client.converse(**request)
    except Exception as exc:  # noqa: BLE001 - any client failure becomes a fallback
        reason = _reason(exc)
        logger.warning("bedrock converse failed: %s (%s)", reason, type(exc).__name__)
        raise AgentUnavailable(reason) from exc
