"""Provider-independent AI layer (Phase 7).

* ``providers``  — adapters that turn a prompt + JSON schema into raw structured output (Anthropic, OpenAI-compatible,
  Claude Code CLI on the owner's subscription — ``claude_cli``, with ``claude_cli.py`` and the limits in ``limits.py``).
* ``agent_ai``   — the agents' AI fallback: only for cases their rules cannot handle; cache, limits, PII masking.
* ``service``    — business-facing gateway: budgets, retries with backoff, Pydantic validation, usage accounting.
* ``schemas``    — the only shapes model output may take (validated before anything is stored or returned).
* ``prompts``    — versioned system prompts; untrusted text is always passed as delimited JSON data.
* ``safety``     — sanitising untrusted text, prompt-injection heuristics and numeric-claim verification.

Business logic (``app.services.intelligence``) never imports a concrete provider.
"""
