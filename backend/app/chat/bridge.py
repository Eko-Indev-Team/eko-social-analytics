"""Container side of the Chat with NADIA ↔ Claude CLI bridge (the host side is ``scripts/nadia_chat_bridge.sh``).

The host script runs these through ``docker exec`` so it never needs to read the repository:

    python -m app.chat.bridge pending [--wait 50]   claim the oldest waiting question; prints "<id> <model>" (or nothing)
    python -m app.chat.bridge system                the system prompt (static)
    python -m app.chat.bridge schema                the JSON schema of the answer
    python -m app.chat.bridge prompt <id>           the question's prompt (facts + question), for the CLI's stdin
    python -m app.chat.bridge ingest <id> [--exit N]  read the CLI's JSON output from stdin and store the answer

``pending`` also writes the ``chat_bridge`` heartbeat (the chat says "Claude offline" when it is older than 3 minutes),
re-checks the caps at claim time (a question over the cap fails instead of being asked) and prunes rows older than
two days. The session is not bound to a workspace: the bridge serves every workspace and the caps are global.
"""

from __future__ import annotations

import argparse
import sys
import time
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.chat import service
from app.core.config import Settings, get_settings
from app.services.common import utcnow


def _session() -> Session:
    from app.core.database import build_engine, build_session_factory

    return build_session_factory(build_engine(get_settings()))()


def heartbeat(db: Session) -> None:
    db.execute(text("INSERT INTO worker_heartbeats (name, last_seen_at, detail) VALUES (:n, :t, CAST(:d AS jsonb)) "
                    "ON CONFLICT (name) DO UPDATE SET last_seen_at = EXCLUDED.last_seen_at, detail = EXCLUDED.detail"),
               {"n": service.BRIDGE_HEARTBEAT, "t": utcnow(), "d": '{"component": "chat bridge"}'})


def claim(db: Session, settings: Settings | None = None) -> Any | None:
    """Oldest waiting question → 'asking' (or 'failed' when the caps are reached). None when nothing waits."""
    from app.models import ChatQuestion

    settings = settings or get_settings()
    row = db.scalars(select(ChatQuestion).where(ChatQuestion.status == "waiting").order_by(ChatQuestion.created_at)
                     .limit(1).with_for_update(skip_locked=True)).first()
    if row is None:
        return None
    used = service.usage(db)
    # This row is itself counted as 'waiting' in the call counts, so compare with one less.
    used = {**used, "calls_day": used["calls_day"] - 1, "calls_5h": used["calls_5h"] - 1}
    reason = service.cap_reason(settings, used)
    now = utcnow()
    if reason is not None:
        row.status, row.answer, row.answered_at = "failed", {"reason": reason}, now
        row.question = row.prompt = None
        return None
    row.status, row.asked_at = "asking", now
    return row


def cmd_pending(wait: float) -> int:
    deadline = time.monotonic() + wait
    with _session() as db:
        service.prune(db)
        db.commit()
        while True:
            heartbeat(db)
            row = claim(db)
            db.commit()
            if row is not None:
                print(f"{row.id} {get_settings().chat_claude_model}")
                return 0
            if time.monotonic() >= deadline:
                return 0
            time.sleep(1.0)


def cmd_prompt(question_id: str) -> int:
    from app.models import ChatQuestion

    with _session() as db:
        row = db.get(ChatQuestion, question_id)
        if row is None or row.status != "asking" or not row.prompt:
            print("not asking", file=sys.stderr)
            return 1
        sys.stdout.write(row.prompt)
    return 0


def cmd_ingest(question_id: str, exit_code: int) -> int:
    from app.ai.claude_cli import parse_output
    from app.models import ChatQuestion

    raw = sys.stdin.read()
    settings = get_settings()
    with _session() as db:
        row = db.get(ChatQuestion, question_id)
        if row is None or row.status != "asking":
            print("not asking", file=sys.stderr)
            return 1
        result = parse_output(raw)
        error = None
        data = None
        if exit_code != 0:
            error = f"CLI exit {exit_code}"
        if result is None:
            error = error or "no JSON from the CLI"
        else:
            data = result.data
            if data is None and result.text.strip():  # plain text answer
                data = {"answer": result.text.strip()}
            if result.is_error:
                error = error or (result.text or "CLI error")[:200]
        service.store_answer(db, settings, row, data, model=(result.model if result else None),
                             input_tokens=(result.input_tokens if result else None),
                             output_tokens=(result.output_tokens if result else None), error=error)
        db.commit()
        print(row.status)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.chat.bridge")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pending")
    p.add_argument("--wait", type=float, default=0.0)
    sub.add_parser("system")
    sub.add_parser("schema")
    p = sub.add_parser("prompt")
    p.add_argument("id")
    p = sub.add_parser("ingest")
    p.add_argument("id")
    p.add_argument("--exit", type=int, default=0, dest="exit_code")
    args = parser.parse_args(argv)
    if args.cmd == "pending":
        return cmd_pending(max(0.0, min(args.wait, 300.0)))
    if args.cmd == "system":
        sys.stdout.write(service.SYSTEM)
        return 0
    if args.cmd == "schema":
        sys.stdout.write(service.dump(service.SCHEMA))
        return 0
    if args.cmd == "prompt":
        return cmd_prompt(args.id)
    return cmd_ingest(args.id, args.exit_code)


if __name__ == "__main__":
    raise SystemExit(main())
