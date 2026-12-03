"""A fake ``claude`` CLI for tests (the real CLI is never called in tests).

``make_fake_cli(tmp_path)`` writes ``claude_fake.py`` (run by the provider with the current interpreter) plus a
``mode.json`` it reads on every call. Each call appends one JSON line to ``calls.jsonl``: argv, the stdin text, the
environment variable *names*, the working directory, and start/end times — so tests can check the command, that the
prompt came on stdin, that secrets were stripped, and that calls never overlapped.

Modes (``FakeCli.set(mode, **options)``):
* ``ok``            — prints a success result whose ``structured_output`` is ``options["data"]``;
* ``invalid_once``  — first call: output that breaks the schema; then like ``ok``;
* ``invalid``       — always output that breaks the schema;
* ``not_logged_in`` — is_error result "Invalid API key · Please run /login", exit 1;
* ``usage_limit``   — is_error result "Claude AI usage limit reached|<epoch>", exit 1;
* ``sleep``         — sleeps ``options["seconds"]`` and then answers like ``ok``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

SCRIPT = r'''
import json, os, sys, time
here = os.path.dirname(os.path.abspath(__file__))
started = time.time()
stdin = sys.stdin.read()
cfg = json.load(open(os.path.join(here, "mode.json"), encoding="utf-8"))
log_path = os.path.join(here, "calls.jsonl")
n = 0
if os.path.exists(log_path):
    n = sum(1 for _ in open(log_path, encoding="utf-8"))
mode = cfg.get("mode", "ok")
if mode == "sleep":
    time.sleep(float(cfg.get("seconds", 0.3)))
model = sys.argv[sys.argv.index("--model") + 1] if "--model" in sys.argv else "?"
usage = {model: {"inputTokens": 100, "outputTokens": 20, "cacheReadInputTokens": 5, "cacheCreationInputTokens": 0}}
out = {"type": "result", "subtype": "success", "is_error": False, "result": "", "modelUsage": usage, "total_cost_usd": 0.0012,
       "usage": {"input_tokens": 100, "output_tokens": 20}}
code = 0
if mode == "not_logged_in":
    out.update(is_error=True, subtype="error", result="Invalid API key · Please run /login")
    code = 1
elif mode == "usage_limit":
    out.update(is_error=True, subtype="error", result="Claude AI usage limit reached|%d" % int(cfg.get("reset", time.time() + 3600)))
    code = 1
elif mode == "invalid" or (mode == "invalid_once" and n == 0):
    out["structured_output"] = {"unexpected": True}
else:
    out["structured_output"] = cfg.get("data", {})
with open(log_path, "a", encoding="utf-8") as fh:
    fh.write(json.dumps({"argv": sys.argv[1:], "stdin": stdin, "env": sorted(os.environ), "cwd": os.getcwd(),
                         "start": started, "end": time.time()}) + "\n")
sys.stdout.write(json.dumps(out))
sys.exit(code)
'''


class FakeCli:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.path = folder / "claude_fake.py"
        self.path.write_text(SCRIPT, encoding="utf-8")
        self.set("ok", data={})

    def set(self, mode: str, **options: Any) -> FakeCli:
        (self.folder / "mode.json").write_text(json.dumps({"mode": mode, **options}), encoding="utf-8")
        return self

    def calls(self) -> list[dict[str, Any]]:
        log = self.folder / "calls.jsonl"
        if not log.exists():
            return []
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]

    def reset_calls(self) -> None:
        (self.folder / "calls.jsonl").unlink(missing_ok=True)


def make_fake_cli(folder: Path) -> FakeCli:
    folder.mkdir(parents=True, exist_ok=True)
    return FakeCli(folder)
