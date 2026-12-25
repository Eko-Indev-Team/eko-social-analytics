"""AI for agents — an **exception handler only**, never the regular path.

Agents always do their normal work with templates and rules. Only when a rule cannot handle a case (an unknown intent,
an unreadable answer, text that is neither a clean pass nor a clear block…) does an agent ask ``AgentAI.ask``. Every
call is frugal and fails soft:

1. off → ``None`` when AI is not configured, the agent's ``ai`` toggle is off, the item is demo data, or an earlier
   call in this run already failed or hit a limit (no retry storms);
2. the user payload passes the privacy gate (``app.ai.privacy``): PII-masked (phones, e-mails, Aadhaar-like numbers,
   @handles) and refused unless Eko approved external processing of customer data; sent as compact delimited JSON;
3. **cache**: sha256(system + user + schema + model) answered from ``ai_response_cache`` for 7 days — repeats are free;
4. **limits**: workspace calls this IST hour / day and the agent's ``aiDailyLimit`` (``app.ai.limits``). Reached → the
   run notes say "AI limit reached, used template" and the agent keeps its template;
5. the provider call (one at a time); errors → template, with a note;
6. one ``ai_usage_records`` row per CLI invocation (tokens, latency, outcome; never text), tokens and the
   *equivalent* cost added to the run.

Callers get the validated Pydantic object or ``None`` (then they use their template/rule result).
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, Callable, TypeVar

from pydantic import BaseModel, ValidationError
from sqlalchemy import select

from app.models import AIResponseCache, AIUsageRecord

from .errors import AIDisabledError, AIError, AIProcessingNotApprovedError
from .limits import AGENT_TASK_PREFIX, CACHE_HIT, CallCounter
from .privacy import prepare_user_text
from .prompts import AGENT_PROMPT_VERSION, data_block
from .providers import AIProvider, build_provider
from .safety import mask_payload
from .schemas import json_schema

if TYPE_CHECKING:  # pragma: no cover
    from app.agents.base import Agent, AgentContext

logger = logging.getLogger("nadia.ai")
T = TypeVar("T", bound=BaseModel)
CACHE_DAYS = 7
DEFAULT_AGENT_AI_DAILY_LIMIT = 20
LIMIT_NOTE = "AI limit reached, used template"

# Tests inject a provider factory here: (settings, model) -> AIProvider.
provider_factory_override: dict[str, Callable[..., AIProvider]] = {}


def cache_key(system: str, user: str, schema: dict[str, Any], model: str) -> str:
    blob = "\n\x1e".join([system, user, json.dumps(schema, sort_keys=True, separators=(",", ":")), model])
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


class AgentAI:
    def __init__(self, ctx: AgentContext, agent_key: str, *, enabled: bool, model: str | None, agent_limit: int) -> None:
        self.ctx, self.agent_key = ctx, agent_key
        self.settings, self.db = ctx.settings, ctx.db
        self.enabled = bool(enabled)
        self.model = model or self.settings.ai_model or "-"
        self.agent_limit = agent_limit
        self.exhausted = False
        self.notes: list[str] = []
        self.stats = {"aiNeeded": 0, "aiUsed": 0, "aiCacheHits": 0, "aiFallback": 0}
        self._provider: AIProvider | None = None
        # Only the agent's OWN active knowledge entries (``ctx.knowledge``, bound to its key); the AI step reads its templates
        # and rules from there (via the snapshot the agent built from it), and every entry read is recorded on the run.
        self.knowledge = getattr(ctx, "knowledge", None)

    @classmethod
    def for_run(cls, ctx: AgentContext, agent: Agent) -> AgentAI:
        raw = (ctx.agent.settings if ctx.agent is not None else None) or {}
        enabled = raw.get("ai", agent.default_settings.get("ai", False))
        model = str(raw.get("aiModel") or agent.default_settings.get("aiModel") or "").strip() or None
        try:
            limit = int((ctx.limits or {}).get("aiDailyLimit", DEFAULT_AGENT_AI_DAILY_LIMIT))
        except (TypeError, ValueError):
            limit = DEFAULT_AGENT_AI_DAILY_LIMIT
        return cls(ctx, agent.key, enabled=enabled is True, model=model, agent_limit=max(0, limit))

    # ------------------------------------------------------------------------------------------- state
    @property
    def available(self) -> bool:
        return self.enabled and self.settings.ai_enabled

    def note(self, text: str) -> None:
        if text not in self.notes:
            self.notes.append(text)

    def summary(self) -> dict[str, Any]:
        return {"enabled": self.enabled, "configured": self.settings.ai_enabled, "model": self.model if self.available else None,
                "dailyLimit": self.agent_limit, **self.stats, "notes": list(self.notes)}

    def close(self) -> None:
        if self._provider is not None:
            self._provider.close()

    def _get_provider(self) -> AIProvider:
        if self._provider is None:
            factory = provider_factory_override.get("factory")
            self._provider = factory(self.settings, self.model) if factory else build_provider(self.settings, model=self.model)
        return self._provider

    # ------------------------------------------------------------------------------------------- record
    def _record(self, outcome: str, *, tokens_in: int | None = None, tokens_out: int | None = None, latency: int = 0, model: str | None = None) -> None:
        self.db.add(AIUsageRecord(workspace_id=self.ctx.workspace_id, task=f"{AGENT_TASK_PREFIX}{self.agent_key}"[:40],
                                  provider=self.settings.ai_provider, model=(model or self.model)[:120], prompt_version=AGENT_PROMPT_VERSION,
                                  outcome=outcome, input_tokens=tokens_in, output_tokens=tokens_out, latency_ms=latency))

    def _add_run_usage(self, tokens_in: int | None, tokens_out: int | None, cost: float | None) -> None:
        run = self.ctx.run
        if run is None:
            return
        run.ai_input_tokens = (run.ai_input_tokens or 0) + int(tokens_in or 0)
        run.ai_output_tokens = (run.ai_output_tokens or 0) + int(tokens_out or 0)
        if cost:
            run.ai_cost_usd = float(run.ai_cost_usd or 0) + float(cost)

    def _fallback(self, note: str | None = None) -> None:
        self.stats["aiFallback"] += 1
        if note:
            self.note(note)

    # ---------------------------------------------------------------------------------------------- ask
    def ask(self, *, system: str, payload: dict[str, Any], schema: type[T], demo: bool = False, max_output_tokens: int = 600) -> tuple[T | None, str | None]:
        """(validated output, model) or (None, None) — the caller then keeps its template / rule result."""
        self.stats["aiNeeded"] += 1
        if demo:
            self._fallback("Demo data: AI is never used, used template")
            return None, None
        if not self.settings.ai_enabled:
            self._fallback()
            return None, None
        if not self.enabled:
            self._fallback("AI is off for this agent, used template")
            return None, None
        if self.exhausted:
            self._fallback()
            return None, None

        try:  # agents work on comments, messages and leads: always customer data
            user = prepare_user_text(self.settings, data_block("INPUT", mask_payload(payload)), data_class="customer")
        except AIProcessingNotApprovedError:
            self._fallback("AI is not approved for customer data on this server, used template")
            return None, None
        schema_json = json_schema(schema)
        key = cache_key(system, user, schema_json, self.model)
        now = datetime.now(timezone.utc)

        cached = self.db.scalar(select(AIResponseCache).where(AIResponseCache.cache_key == key))
        if cached is not None and cached.expires_at > now:
            try:
                out = schema.model_validate(cached.data)
            except ValidationError:
                out = None
            if out is not None:
                cached.hits = (cached.hits or 0) + 1
                self._record(CACHE_HIT, model=cached.model)
                self.stats["aiCacheHits"] += 1
                self.stats["aiUsed"] += 1
                return out, cached.model

        counter = CallCounter(self.settings, self.db, self.ctx.workspace_id)
        self.db.flush()
        reached = counter.blocked(self.agent_key, self.agent_limit)
        if reached:
            self.exhausted = True
            self._fallback(LIMIT_NOTE)
            logger.info("agent ai limit reached agent=%s limit=%s", self.agent_key, reached)
            return None, None

        started = time.perf_counter()
        try:
            provider = self._get_provider()
            result = provider.complete_structured(system=system, user=user, schema_name=schema.__name__, schema=schema_json,
                                                  max_output_tokens=max_output_tokens)
        except AIError as exc:
            self.exhausted = True  # one failure per run is enough: no retry storm
            calls = getattr(exc, "calls", 0 if isinstance(exc, AIDisabledError) else 1)
            for _ in range(calls):
                self._record(exc.category, latency=int((time.perf_counter() - started) * 1000))
            counter.add(calls, self.agent_key)
            self._fallback(LIMIT_NOTE if exc.category == "rate_limited" else f"AI unavailable ({exc.category}), used template")
            return None, None

        for _ in range(max(0, result.calls - 1)):
            self._record("invalid_output")
        self._record("ok", tokens_in=result.input_tokens, tokens_out=result.output_tokens, latency=result.latency_ms, model=result.model)
        counter.add(result.calls, self.agent_key)
        self._add_run_usage(result.input_tokens, result.output_tokens, result.cost_usd)
        try:
            out = schema.model_validate(result.data)
        except ValidationError:
            self._fallback("AI answer did not match the expected shape, used template")
            return None, None
        if cached is not None:  # an expired entry: refresh it in place
            cached.data, cached.model, cached.created_at, cached.expires_at = out.model_dump(mode="json"), result.model[:120], now, now + timedelta(days=CACHE_DAYS)
        else:
            self.db.add(AIResponseCache(workspace_id=self.ctx.workspace_id, cache_key=key, task=self.agent_key[:40], model=result.model[:120],
                                        data=out.model_dump(mode="json"), expires_at=now + timedelta(days=CACHE_DAYS)))
        self.db.flush()
        self.stats["aiUsed"] += 1
        return out, result.model
