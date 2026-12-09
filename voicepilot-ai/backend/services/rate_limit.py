"""
Per-user / per-IP rate limiting with Redis (already running as the Celery
broker, so no new infrastructure).

Fixed-window counters: one Redis key per (limit, subject, window), e.g.
"rl:uploads:user:7:20431" for user 7 on day number 20431. INCRBY counts the
request, the key expires when its window ends, and a count above the limit
is rejected with 429 + Retry-After.

Fails OPEN: if Redis is unreachable, requests are allowed (and a warning is
logged). A rate limiter must never be the reason the whole app is down.
"""

import logging
import math
import os
import time

import redis
from fastapi import HTTPException

from config import RATE_LIMIT_ENABLED

logger = logging.getLogger(__name__)

_client = None


def _redis():
    global _client
    if _client is None:
        _client = redis.Redis.from_url(
            os.getenv("REDIS_URL", "redis://localhost:6379/0"),
            socket_timeout=1, socket_connect_timeout=1,
        )
    return _client


def _human_wait(seconds: int) -> str:
    if seconds < 90:
        return "a minute"
    if seconds < 90 * 60:
        return f"{math.ceil(seconds / 60)} minutes"
    return f"{math.ceil(seconds / 3600)} hours"


def check_rate_limit(
    name: str,
    subject: str,
    limit: int,
    window_seconds: int,
    message: str,
    cost: int = 1,
    client=None,
    now: float | None = None,
) -> None:
    """
    Counts `cost` against `subject`'s budget for `name` in the current window
    and raises 429 if that goes over `limit`. `message` is shown to the user,
    followed by when they can try again.
    """
    if not RATE_LIMIT_ENABLED or limit <= 0 or cost <= 0:
        return

    now = time.time() if now is None else now
    window_index = int(now // window_seconds)
    key = f"rl:{name}:{subject}:{window_index}"

    try:
        r = client or _redis()
        count = r.incrby(key, cost)
        if count == cost:
            # First hit in this window: clean the key up when the window ends.
            r.expire(key, window_seconds)
    except redis.RedisError as e:
        logger.warning("Rate limiter unavailable, allowing request (%s): %s", key, e)
        return

    if count > limit:
        retry_after = int(window_seconds - (now % window_seconds)) + 1
        raise HTTPException(
            status_code=429,
            detail=f"{message} Try again in {_human_wait(retry_after)}.",
            headers={"Retry-After": str(retry_after)},
        )
