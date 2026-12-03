# Claude bridge (server)

NADIA runs in Docker (compose project `eko-social-analytics`), so its containers cannot run the Claude Code CLI that
is installed on the host for the Linux user `mansi`. `bridge.py` is a tiny stdlib-only HTTP server that runs on the
host as `mansi` and runs the CLI for NADIA, one call at a time.

**Shared limits.** The bridge uses mansi's Claude subscription. That subscription's 5-hour usage window is shared with
the owner's own Claude Code work and with DISHA on the same server. NADIA therefore only calls AI when an agent's rules
cannot handle a case, with one call at a time, `AI_HOURLY_CALL_LIMIT=20`, `AI_DAILY_CALL_LIMIT=200`, a per-agent
`aiDailyLimit` (20) and a 7-day cache. When a limit is reached, or the subscription says "usage limit reached",
agents quietly use their templates.

## Install (as `mansi`)

```sh
# 1. The CLI must be installed and logged in for this user (once, interactively):
claude --version && claude        # sign in with the subscription, then /exit

# 2. Copy the bridge
mkdir -p ~/claude-bridge ~/.config/claude-bridge ~/.config/systemd/user
cp deploy/claude-bridge/bridge.py ~/claude-bridge/
cp deploy/claude-bridge/claude-bridge.service ~/.config/systemd/user/

# 3. The token (the same value goes into NADIA's .env as AI_CLI_BRIDGE_TOKEN)
TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
printf 'CLAUDE_BRIDGE_TOKEN=%s\n' "$TOKEN" > ~/.config/claude-bridge/env
# Optional: CLAUDE_BRIDGE_CLI=/home/mansi/.local/bin/claude, CLAUDE_BRIDGE_BIND=127.0.0.1,172.17.0.1, CLAUDE_BRIDGE_PORT=8765
chmod 600 ~/.config/claude-bridge/env

# 4. Start it, and keep it running when mansi is logged out
systemctl --user daemon-reload
systemctl --user enable --now claude-bridge
sudo loginctl enable-linger mansi
systemctl --user status claude-bridge
curl -s http://127.0.0.1:8765/healthz     # {"ok": true, ...}
```

## NADIA side (`.env` next to `docker-compose.yml`)

```
AI_PROVIDER=claude_cli
AI_MODEL=claude-haiku-5-5
AI_CLI_BRIDGE_URL=http://host.docker.internal:8765
AI_CLI_BRIDGE_TOKEN=<the same token as in ~/.config/claude-bridge/env>
AI_CLI_MAX_CONCURRENCY=1
AI_HOURLY_CALL_LIMIT=20
AI_DAILY_CALL_LIMIT=200
```

`docker-compose.yml` maps `host.docker.internal` to the host (`extra_hosts: host-gateway`) for `api` and `worker`.
Then run `docker compose up -d`. Check from a container:
`docker compose exec api python -m scripts.check_ai` (makes one tiny call).

## Network notes

* The bridge listens on `127.0.0.1` and `172.17.0.1` (the `docker0` gateway, which is what `host-gateway` resolves to).
  It never binds `0.0.0.0` unless you set `CLAUDE_BRIDGE_BIND` that way — don't.
* With a host firewall (ufw), allow the compose network to reach port 8765, e.g.
  `sudo ufw allow from 172.16.0.0/12 to 172.17.0.1 port 8765 proto tcp`.
* Every request needs `Authorization: Bearer <token>` (constant-time compare). Bodies over 1 MB are refused. One CLI
  call runs at a time; up to 4 wait; more get `429`. Each call times out after `CLAUDE_BRIDGE_TIMEOUT` (120 s).
* Logs (`journalctl --user -u claude-bridge`) contain timings and exit codes only — never prompts or answers.

## Rotating the token

Write a new token to `~/.config/claude-bridge/env`, `systemctl --user restart claude-bridge`, put the same value in
NADIA's `.env` as `AI_CLI_BRIDGE_TOKEN`, then `docker compose up -d api worker`.
