#!/usr/bin/env bash
# Chat with NADIA → Claude CLI bridge (host side). Runs as the server user who is logged in to the Claude CLI and may
# use docker (e.g. mansi). It never reads the NADIA repository: everything comes from the API container via docker exec.
#
# One question at a time: claim the oldest waiting chat question, run `claude -p` once (no tools, no MCP, no session,
# cheap model, empty working directory), hand the JSON reply back. Caps are enforced inside the container (claim time).
#
# One-time setup (as that user):
#   docker exec eko-social-analytics-api-1 cat /app/scripts/nadia_chat_bridge.sh > ~/nadia_chat_bridge.sh
#   chmod 700 ~/nadia_chat_bridge.sh
#   crontab -e   and add:
#     @reboot   flock -n $HOME/.nadia_chat_bridge.lock ~/nadia_chat_bridge.sh >> ~/nadia_chat_bridge.log 2>&1
#     * * * * * flock -n $HOME/.nadia_chat_bridge.lock ~/nadia_chat_bridge.sh >> ~/nadia_chat_bridge.log 2>&1
# (the every-minute line restarts the loop if it ever stops; flock keeps it to one copy; the lock lives in $HOME, not
# /tmp, so other users cannot hold or pre-create it).
#
# Settings (environment, all optional):
#   NADIA_CHAT_CONTAINER   API container name       (default eko-social-analytics-api-1)
#   NADIA_CHAT_CLAUDE      path to the claude CLI   (default: claude on PATH, then ~/.local/bin/claude)
#   NADIA_CHAT_TIMEOUT     seconds per Claude call  (default 150)
#   NADIA_CHAT_WAIT        seconds one poll waits   (default 50)
set -u

CONTAINER="${NADIA_CHAT_CONTAINER:-eko-social-analytics-api-1}"
CLAUDE_BIN="${NADIA_CHAT_CLAUDE:-$(command -v claude || echo "$HOME/.local/bin/claude")}"
TIMEOUT="${NADIA_CHAT_TIMEOUT:-150}"
WAIT="${NADIA_CHAT_WAIT:-50}"

log() { printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"; }
inapi() { docker exec "$@"; }

if [ ! -x "$CLAUDE_BIN" ]; then
  log "claude CLI not found ($CLAUDE_BIN); set NADIA_CHAT_CLAUDE"; exit 1
fi
log "bridge started (container $CONTAINER)"

while true; do
  line="$(inapi "$CONTAINER" python -m app.chat.bridge pending --wait "$WAIT" 2>/dev/null)"
  if [ $? -ne 0 ]; then
    log "container not reachable; retrying in 30 s"; sleep 30; continue
  fi
  [ -z "$line" ] && continue
  id="${line%% *}"; model="${line#* }"
  case "$id" in chq_*) ;; *) log "unexpected reply: $line"; sleep 5; continue ;; esac

  work="$(mktemp -d)"
  system="$(inapi "$CONTAINER" python -m app.chat.bridge system)"
  schema="$(inapi "$CONTAINER" python -m app.chat.bridge schema)"
  started=$(date +%s)
  inapi "$CONTAINER" python -m app.chat.bridge prompt "$id" > "$work/prompt.txt"
  ( cd "$work" && timeout "$TIMEOUT" "$CLAUDE_BIN" -p --system-prompt "$system" --json-schema "$schema" \
      --tools "" --strict-mcp-config --setting-sources "" --disable-slash-commands --no-session-persistence \
      --model "$model" --output-format json < prompt.txt > out.json 2> err.txt )
  rc=$?
  result="$(inapi -i "$CONTAINER" python -m app.chat.bridge ingest "$id" --exit "$rc" < "$work/out.json")"
  log "$id model=$model rc=$rc secs=$(( $(date +%s) - started )) -> ${result:-ingest failed}"
  [ $rc -ne 0 ] && head -c 300 "$work/err.txt" | tr '\n' ' ' && echo
  rm -rf "$work"
done
