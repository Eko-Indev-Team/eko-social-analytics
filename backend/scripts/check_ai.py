"""Check the configured AI provider with one tiny structured call.

    python -m scripts.check_ai                       # from backend/
    docker compose exec api python -m scripts.check_ai

Prints the provider, the model, the tokens used and OK or the error category. Never prints keys, tokens, URLs with
credentials, prompts or the answer text. It makes exactly one provider call (two only if the first answer is malformed
and the provider retries once), so run it sparingly: with ``claude_cli`` it uses the shared Claude subscription.
It does not write usage rows and is not counted by the hourly/daily limits.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import BaseModel, ConfigDict, Field  # noqa: E402

from app.ai.errors import AIError  # noqa: E402
from app.ai.providers import build_provider  # noqa: E402
from app.ai.schemas import json_schema  # noqa: E402
from app.core.config import get_settings  # noqa: E402


class Ping(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ok: bool
    word: str = Field(max_length=20)


def main() -> int:
    settings = get_settings()
    mode = "bridge" if settings.ai_provider == "claude_cli" and settings.ai_cli_bridge_url else "local CLI" if settings.ai_provider == "claude_cli" else "http"
    print(f"provider: {settings.ai_provider} ({mode})")
    print(f"model:    {settings.ai_model or '-'}")
    if not settings.ai_enabled:
        print("result:   NOT CONFIGURED (AI_PROVIDER=none, or the Claude Code CLI / bridge was not found)")
        return 2
    provider = None
    try:
        provider = build_provider(settings)
        result = provider.complete_structured(system="Answer with ok=true and the word 'pong'.", user="ping", schema_name="Ping",
                                              schema=json_schema(Ping), max_output_tokens=50)
        Ping.model_validate(result.data)
    except AIError as exc:
        print(f"result:   ERROR {exc.category}: {exc.safe_message}")
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"result:   ERROR {exc.__class__.__name__}")
        return 1
    finally:
        if provider is not None:
            provider.close()
    print(f"model used: {result.model}")
    print(f"tokens:   in={result.input_tokens} out={result.output_tokens} calls={result.calls}"
          + (f" equivalent cost=${result.cost_usd:.4f} (not billed on a subscription)" if result.cost_usd else ""))
    print(f"latency:  {result.latency_ms} ms")
    print("result:   OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
