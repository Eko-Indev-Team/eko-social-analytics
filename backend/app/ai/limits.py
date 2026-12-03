"""Server-side limits for the shared Claude subscription (``claude_cli``), enforced before any provider call.

* ``cli_slot`` — at most ``AI_CLI_MAX_CONCURRENCY`` CLI calls at once: a Redis lock (``SET NX PX``, released with a
  compare-and-delete script) when ``REDIS_URL`` is set, so the API and every worker process share it; otherwise a
  process-wide semaphore (all threads of this process).
* ``CallCounter`` — provider calls per workspace per IST day (``AI_DAILY_CALL_LIMIT``) and per IST clock hour
  (``AI_HOURLY_CALL_LIMIT``), plus per agent per IST day (the agent's ``aiDailyLimit``). Counted in Redis with a TTL when
  Redis is configured, otherwise read from ``ai_usage_records`` (the table the existing budgets use; one row per CLI
  invocation, cache hits are recorded as ``outcome = 'cache_hit'`` and never count).

Nothing here ever raises because Redis is down: it falls back to the process semaphore / the database.
"""

from __future__ import annotations

import logging
import secrets
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import AIUsageRecord

logger = logging.getLogger("nadia.ai")
IST = timezone(timedelta(hours=5, minutes=30))
CACHE_HIT = "cache_hit"
AGENT_TASK_PREFIX = "agent:"
_RELEASE = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end"

_semaphores: dict[int, threading.BoundedSemaphore] = {}
_sem_lock = threading.Lock()
_redis_clients: dict[str, Any] = {}
# Tests inject a fake client here (url → client).
redis_override: dict[str, Any] = {}


def redis_client(settings: Settings) -> Any | None:
    url = settings.redis_url
    if not url:
        return None
    if url in redis_override:
        return redis_override[url]
    if url not in _redis_clients:
        import redis

        _redis_clients[url] = redis.Redis.from_url(url, socket_timeout=2, socket_connect_timeout=2)
    return _redis_clients[url]


def _semaphore(n: int) -> threading.BoundedSemaphore:
    with _sem_lock:
        if n not in _semaphores:
            _semaphores[n] = threading.BoundedSemaphore(n)
        return _semaphores[n]


class SlotBusy(Exception):
    """No CLI slot became free within the wait time."""


@contextmanager
def cli_slot(settings: Settings, *, wait_seconds: float | None = None, poll: float = 0.25) -> Iterator[None]:
    n = max(1, int(settings.ai_cli_max_concurrency))
    wait = settings.ai_cli_timeout_seconds if wait_seconds is None else wait_seconds
    client = redis_client(settings)
    if client is not None:
        token = secrets.token_hex(8)
        ttl_ms = int((settings.ai_cli_timeout_seconds + 30) * 1000)
        deadline = time.monotonic() + wait
        key = None
        try:
            while key is None:
                for i in range(n):
                    candidate = f"nadia:ai:cli-slot:{i}"
                    if client.set(candidate, token, nx=True, px=ttl_ms):
                        key = candidate
                        break
                if key is None:
                    if time.monotonic() >= deadline:
                        raise SlotBusy()
                    time.sleep(poll)
        except SlotBusy:
            raise
        except Exception as exc:  # noqa: BLE001 — Redis down: the process semaphore still serialises this process
            logger.warning("AI slot: Redis unavailable (%s), using the process semaphore", exc.__class__.__name__)
            client = None
        if client is not None:
            try:
                yield
            finally:
                try:
                    client.eval(_RELEASE, 1, key, token)
                except Exception:  # noqa: BLE001 — the TTL frees it
                    pass
            return
    sem = _semaphore(n)
    if not sem.acquire(timeout=wait):
        raise SlotBusy()
    try:
        yield
    finally:
        sem.release()


# ---------------------------------------------------------------------------------------------- counters
def ist_day_start(now: datetime) -> datetime:
    return now.astimezone(IST).replace(hour=0, minute=0, second=0, microsecond=0)


def ist_hour_start(now: datetime) -> datetime:
    return now.astimezone(IST).replace(minute=0, second=0, microsecond=0)


class CallCounter:
    def __init__(self, settings: Settings, db: Session, workspace_id: str, *, now: datetime | None = None) -> None:
        self.settings, self.db, self.workspace_id = settings, db, workspace_id
        self.now = now
        self._redis = redis_client(settings)

    def _now(self) -> datetime:
        return self.now or datetime.now(timezone.utc)

    def _keys(self, agent_key: str | None) -> dict[str, tuple[str, int]]:
        now = self._now().astimezone(IST)
        base = f"nadia:ai:calls:{self.workspace_id}"
        keys = {"day": (f"{base}:d:{now:%Y%m%d}", 2 * 86400), "hour": (f"{base}:h:{now:%Y%m%d%H}", 2 * 3600)}
        if agent_key:
            keys["agent"] = (f"{base}:a:{agent_key}:{now:%Y%m%d}", 2 * 86400)
        return keys

    def _db_counts(self, agent_key: str | None) -> dict[str, int]:
        now = self._now()
        base = select(func.count()).select_from(AIUsageRecord).where(AIUsageRecord.workspace_id == self.workspace_id,
                                                                     AIUsageRecord.outcome != CACHE_HIT)
        out = {"day": self.db.scalar(base.where(AIUsageRecord.created_at >= ist_day_start(now))) or 0,
               "hour": self.db.scalar(base.where(AIUsageRecord.created_at >= ist_hour_start(now))) or 0}
        if agent_key:
            out["agent"] = self.db.scalar(base.where(AIUsageRecord.created_at >= ist_day_start(now),
                                                     AIUsageRecord.task == f"{AGENT_TASK_PREFIX}{agent_key}")) or 0
        return {k: int(v) for k, v in out.items()}

    def counts(self, agent_key: str | None = None) -> dict[str, int]:
        if self._redis is not None:
            try:
                keys = self._keys(agent_key)
                values = self._redis.mget([k for k, _ in keys.values()])
                return {name: int(v or 0) for name, v in zip(keys, values)}
            except Exception as exc:  # noqa: BLE001
                logger.warning("AI counters: Redis unavailable (%s), counting from the database", exc.__class__.__name__)
        return self._db_counts(agent_key)

    def add(self, n: int = 1, agent_key: str | None = None) -> None:
        """Redis only (the database fallback counts the usage rows that are written for every call anyway)."""
        if self._redis is None or n <= 0:
            return
        try:
            for key, ttl in self._keys(agent_key).values():
                self._redis.incrby(key, n)
                self._redis.expire(key, ttl)
        except Exception as exc:  # noqa: BLE001
            logger.warning("AI counters: Redis unavailable (%s)", exc.__class__.__name__)

    def blocked(self, agent_key: str | None = None, agent_limit: int | None = None) -> str | None:
        """Which limit is reached ("hourly" | "daily" | "agent daily") or None."""
        c = self.counts(agent_key)
        if self.settings.ai_hourly_call_limit and c["hour"] >= self.settings.ai_hourly_call_limit:
            return "hourly"
        if self.settings.ai_daily_call_limit and c["day"] >= self.settings.ai_daily_call_limit:
            return "daily"
        if agent_key and agent_limit is not None and c.get("agent", 0) >= agent_limit:
            return "agent daily"
        return None
