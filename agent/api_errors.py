"""Persist retry timing without retrying requests or exposing response bodies."""
from email.utils import parsedate_to_datetime
import math
import time
import traceback
from pathlib import Path


def error_info(exc):
    now = time.time()
    status = getattr(exc, "status_code", None)
    info = {"type": type(exc).__name__, "status_code": status if type(status) is int else None}
    # Trace locations only: do not log exception text, request headers,
    # credentials, local variables, or provider response bodies.
    frames = traceback.extract_tb(exc.__traceback__)
    if frames:
        info["trace_locations"] = [
            {"file": Path(frame.filename).name, "line": frame.lineno, "function": frame.name}
            for frame in frames[-6:]
        ]
    headers = getattr(getattr(exc, "response", None), "headers", {}) or {}
    value = headers.get("retry-after") or headers.get("Retry-After")
    if value is not None:
        try:
            delay = float(value)
        except (TypeError, ValueError):
            try:
                delay = parsedate_to_datetime(str(value)).timestamp() - now
            except (TypeError, ValueError, OverflowError):
                delay = 0
        if math.isfinite(delay) and delay > 0:
            info["retry_at"] = now + delay
    # All observers of the same HTTP response must share one absolute deadline.
    # Recomputing relative Retry-After later can leave the session blocked
    # immediately after the scheduler has finished waiting.
    if status==429:
        retry_at=getattr(exc,"_avitohack_retry_at",None)
        if retry_at is None:
            retry_at=info.get("retry_at",now+60)
            exc._avitohack_retry_at=retry_at
        info["retry_at"]=retry_at
    return info
