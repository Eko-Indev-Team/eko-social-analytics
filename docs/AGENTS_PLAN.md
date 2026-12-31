# NADIA agents: plan (2026-12-02)

The goal is ten agents that take routine work off the Eko team.
Each agent proposes or takes actions inside NADIA. People stay in control: an approval inbox, autonomy levels per
agent, spend and volume limits, a kill switch, and a full audit trail. Agents learn from human edits through
telemetry and a golden evaluation set.

House rules (unchanged):
- **No fake behaviour.** When Meta, WhatsApp, the AI provider or a data source is not configured, the agent reports
  `not_configured` and does nothing. It never makes numbers up.
- **Secrets stay in `backend/.env` only.**
- **UI text** goes through `t()`/`msg()`.
- **The qualification rules do not change** (`docs/LEAD_QUALIFICATION.md`).

## 1. Foundation: the agent harness (Phase 0, built first)

### Data (migration `e5b8c1d4a2f6`, after `d2a7f5c3e9b1`)
- `agents`: one row per agent per workspace.
  - Columns: `key` (e.g. `lead_followup`), `enabled`, `autonomy_level` (0–3), `limits` (JSON: daily/monthly caps,
    max budget change %, max messages/day, quiet hours), `schedule` (cron-like string or null), `settings` (JSON,
    agent-specific), `paused_reason`, `last_run_at`, `updated_by`.
- `agent_runs`: one row per run.
  - Columns: trigger (`schedule | event | manual`), event ref, status
    (`queued | running | succeeded | failed | skipped_not_configured | cancelled`), started/finished, counts, error,
    AI tokens and cost, and a **context snapshot**: the exact inputs the agent saw (ids, numbers, prompt version).
    This is the blueprint's immutable context snapshotting.
- `agent_actions`: what an agent wants to do or did.
  - Identity: `run_id`, `agent_key`, `kind` (e.g. `send_whatsapp`, `reply_comment`, `pause_ad`, `change_budget`,
    `create_campaign_draft`, `schedule_post`, `send_report`), `target` (type + id).
  - Content: `payload` (the exact thing to send or do), `rationale` (plain-language "why"), `evidence` (the data rows
    and numbers it used, shown in the UI), `confidence` (0–1), `risk` (`low | medium | high`).
  - State: `status` (`proposed | approved | modified | rejected | executing | done | failed | undone | expired`),
    `requires_approval`, `decided_by`, `decided_at`, `final_payload` (after a human edit), `result`, `undo` (how to
    reverse it, when possible), `expires_at`.
- `agent_feedback`: human edits and implicit signals.
  - Edit distance between the proposed and the final text, accept / modify / reject, copy events, and an optional
    reason.
- `agent_eval_cases` and `agent_eval_runs`: the golden dataset (input, expected output or assertions) and the result
  of each evaluation run.

### Engine (`backend/app/agents/`)
- `base.py` holds the `Agent` class.
  - Metadata: `key`, `title`, `description`, `required_sources` (e.g. `meta_ads`, `whatsapp`, `ai`,
    `facebook_page`), `default_limits`.
  - Methods: `collect(ctx)` gathers the context snapshot, `plan(ctx)` returns proposed actions, and `execute(action)`
    performs one approved action through a registered **tool**.
- `tools.py` is the tool registry. Each tool has a name, risk level, permission it needs, `dry_run()`, `run()` and
  optional `undo()`. Tools wrap NADIA's own services (lead update, comment reply, Meta ad pause or budget change,
  publish, WhatsApp send). Dangerous or expensive tools always need approval (`requires_approval=True` whatever the
  autonomy level).
- `runner.py` runs a full cycle.
  - Steps: check the agent is enabled and not paused, check its required sources, take the context snapshot, call
    `plan`, apply the limits, then decide per action. **L0** only suggests (no execute button). **L1** waits for
    approval. **L2** auto-executes low-risk actions inside the limits. **L3** auto-executes everything except
    approval-required tools.
  - Execution is idempotent, every action is audited (`activity_events`), and per-agent locks prevent overlapping
    runs.
- AI calls go through the existing `app/ai` service (`generate` with structured schemas, prompt versions, cost
  tracking, safety checks). Agents use AI only to write text and to rank options. Numbers come from deterministic
  analytics. With `AI_PROVIDER=none`, agents that need AI are skipped with `skipped_not_configured`.
- Triggers come from two places:
  - Celery beat: one job checks which agents are due by schedule.
  - Events: new ad lead (sync), new Instagram lead, new Instagram or Facebook comment, sync failure, and later the
    Meta webhooks. Both go to the agent queue on the existing worker.
- The **kill switch** sets `enabled=false` and cancels queued or proposed actions. It is one click in the UI and one
  API call, and it is audited.

### API (`/agents`)
- **Reading the inbox (Members):**
  - `GET /agents`: agents with status, autonomy, limits, last run and 7-day metrics.
  - `GET /agents/{key}/runs` and `GET /agents/runs/{id}` (runs, with the context snapshot).
  - `GET /agents/actions?status=proposed&agent=`: the approval inbox.
- **Deciding on actions (Editors and above, or the permission each tool needs):** `POST /agents/actions/{id}/approve`,
  `/modify` (edited payload, then approve), `/reject` (reason) and `/undo`.
- **Settings (Admins and above):** `PATCH /agents/{key}` (enabled, autonomy, limits, schedule, settings),
  `POST /agents/{key}/run` (run now), and `POST /agents/{key}/kill`.
- **Metrics and evaluation:** `GET /agents/metrics` (acceptance rate, edit distance trend, time to approve, task
  completion rate, and the actions per agent). `GET /agents/eval` and `POST /agents/eval/run` (Admins and above).

### UI
- **New sidebar section "Agents".**
  - **Agents** (`/agents`): a card per agent showing status, autonomy level, sources (green or red), last run,
    7-day numbers, Run now, Pause, and a settings drawer for limits, schedule and agent-specific settings.
  - **Inbox** (`/agents/inbox`): cards for proposed actions. Each card shows "Why" (rationale plus evidence rows),
    confidence and risk chips, and the payload in an **inline editor**. A human edit counts as the signal, not a
    thumbs-up. The buttons are **Approve**, **Edit and approve**, **Reject (reason)**, and **Undo** for done actions.
  - **Activity** (`/agents/runs`): the timeline of runs with a collapsible "Thinking trace": what the agent saw, what
    it proposed and what happened.
  - **Metrics** (`/agents/metrics`): acceptance rate, edit distance, task completion rate, time saved, and the evaluation
    results.
- **Freshness badges** on every data source ("Meta ads synced 12 min ago").

## 2. The ten agents (Phase 1 onwards)

| # | Key | What it does | Trigger | Main tools | Needs |
|---|---|---|---|---|---|
| 1 | `lead_followup` | **Every new lead** (Facebook or Instagram form, Instagram comment or DM): runs the SBI/ESAF check; asks for missing details (PIN, education, investment) in the lead's language; pitches ESAF when SBI does not fit; marks qualified leads and hands them over (Zoho or Kiosk export, caller assignment); sends reminders after 24 h and 72 h; stops when the lead says no. | event (new lead) and hourly | `send_whatsapp`, `send_instagram_dm`, `update_lead`, `assign_lead`, `export_lead` | WhatsApp Cloud API (or AutoGMap's), `instagram_manage_messages`; AI for wording (templates without AI) |
| 2 | `engagement_responder` | **Comments on Instagram and Facebook** (not DMs: NADIA stored no DMs, and since phase 3 DMs are the DM Responder's, §2b): sorts each one by intent (the existing classifier), drafts a reply in the same language from the FAQ knowledge base, hides spam, and hands hard or complaint cases to a person. Comments from applicants are the Comment lead catcher's (§2b). | event (new comment) and every 15 min | `reply_instagram_comment`, `reply_facebook_comment`, `hide_comment`, `convert_to_lead` (no `reply_dm`) | Instagram comment scope, Facebook Page scopes, AI |
| 3 | `ads_watchdog` | **Every morning**: cost per lead for each ad and each platform, ad fatigue (frequency, CTR drop), spend pacing against budget, spend spikes and live lead ads with no leads (the only agent that watches spend). Proposes pausing expensive ads, moving budget between Facebook and Instagram or ad sets, and refreshing tired creatives. Each change is capped at ±20%/day. | daily 08:00 IST and on sync | `pause_ad`, `resume_ad`, `change_budget` | Meta Ads token with `ads_management` |
| 4 | `campaign_planner` | **Weekly**: suggests the next campaigns (districts with SBI branch coverage, past CPL by district and platform, lead goal) and creates **draft** campaigns in the New campaign flow (dry run). | weekly (Mon) and manual | `create_campaign_draft` | SBI pincodes reference, Meta history; AI for the write-up |
| 5 | `creative_studio` | **Ad copy and picture variants** per language and audience, inside the guardrails (approved CTAs, locked phrases). It learns from Experiments results which angle wins and proposes A/B variants for active campaigns. | weekly and on fatigue from #3 | `add_draft_variant` | AI (text), image generation if configured |
| 6 | `compliance_guard` | **Before anything is published** (ads, posts, replies, messages): checks banned claims ("guaranteed income"), SBI/ESAF brand rules, Meta ad policy keywords, PII in public replies, and language mismatches. It blocks or flags with reasons. It also runs inside other agents' plans. | inline and nightly sweep | `flag_content`, `block_action` | rules file; AI optional (rules work without AI) |
| 7 | `content_scheduler` | **Organic posts for Instagram and the Facebook Page** at the times the Weekly content calendar set (§2b): reuses top Instagram reels as Facebook posts, fills the planned times with captions approved in the Creative studio (since phase 3), and schedules approved ones. Setting `firstComment` (on by default): after each post goes live it comments the tracked kiosk.eko.in link, so sign-ups show as organic Facebook / Instagram (see `docs/PUBLISHING.md`); its posts show on the Content calendar with an Agent tag. | daily and manual | `schedule_instagram_post`, `schedule_facebook_post` | `instagram:publish`, Facebook Page permissions; no AI |
| 8 | `reporter` | **Daily EOD and weekly report** (leads by platform, Total spent, CPL, qualified, best ads and posts, issues) by email. Updates the team's task-tracker sheet (Google Sheets API, optional). Friday win summary. | daily 19:00 IST, weekly Fri | `send_email_report`, `update_tracker_sheet` | SMTP (set), a Google Sheets service account (optional), AI for the narrative (numbers are deterministic) |
| 9 | `funnel_roi` | **Joins NADIA leads with what happened next**: Kiosk application → CSP onboarded (TARA). Cost per real CSP by campaign, platform and district, and progress against the ₹1 Crore goal. Alerts once a week only when the goal is behind pace; the Reporter sends the numbers. | weekly (Mon) | `import_funnel_outcomes` | an outcome feed: CSV upload now; the Kiosk/TARA API (Kiosk KAI) when an endpoint and token are given |
| 10 | `ops_watchdog` | **Health**: expiring tokens, failed syncs, missing Meta permissions, an unhealthy worker or beat, and agents switched off while their data waits. Spend is the Ads watchdog's (§2b). Alerts by email and in-app, and proposes the fix (reconnect link). | every 15 min | `notify`, `open_incident` | none (reads NADIA's own state) |

**Defaults.** Every agent starts **disabled at L1** (draft and wait for approval). Exceptions:
- `ops_watchdog` and `reporter` start at **L2** because they only notify.
- `compliance_guard` is always on as a check inside the other agents.

Messages to people (WhatsApp, DMs, public replies) and money changes (budgets, pausing, publishing) **always need
approval**. An Owner can lift that per tool once the metrics justify it (acceptance > 75%, edit distance near 0).

## 2b. One owner for every job (owner decision, 2026-12-25)

**(a) The rule.** One agent for every job, and each agent has its own knowledge base. No agent does another agent's
work. Whatever happens, we can tell which agent did it, so a mistake is never blamed on the wrong agent. The end goal
is end-to-end autonomy. For now the agents must at least run automatically.

**(b) The map.** The jobs follow the funnel, from goal to report. All agents are built (phase 3 added the last four, switched off at L1).

| Stage | Agent | Its job (and nothing else) | Its own knowledge base | Status |
|---|---|---|---|---|
| Goal | Goal Keeper (`goal_keeper`) | Turns the ₹1 Cr goal into weekly lead and spend targets and keeps the goal live | goal, period, target rules | built (phase 3) |
| Plan | Campaign planner (`campaign_planner`) | Which districts to target next and the draft campaigns | district CPL history, SBI coverage, budget rules | built |
| Plan | Weekly content calendar (`content_calendar`) | What to post and **when**: the weekly plan and the posting slots | pillars, slot rules, past post engagement | built |
| Create | Creative studio (`creative_studio`) | Ad copy and picture variants, and **post captions** (since phase 3) | angle templates, guardrails, angle results, caption templates, repost template | built |
| Check | Compliance guard (`compliance_guard`) | Blocks or flags risky words before anything goes out | compliance rules file | built |
| Check | Link Keeper (`link_keeper`) | Every apply link is tracked and works | apply hosts, UTM rules, check limits | built (phase 3) |
| Publish | Content scheduler (`content_scheduler`) | Schedules organic posts at the calendar's times | caption-use rule (captions come from the Creative studio), media library | built |
| Publish | Ad Launcher (`ad_launcher`) | Publishes approved campaign drafts to Meta, PAUSED | launch checklist | built, waiting for Meta permission (`ads_management`) |
| Engage | Engagement responder (`engagement_responder`) | Public replies to comments, hiding spam, team tasks for hard cases | FAQ replies, intent rules | built |
| Engage | Comment lead catcher (`lead_catcher`) | Comments from people who want to apply: the private reply with the apply link | private-reply templates | built |
| Engage | DM Responder (`dm_responder`) | Answers Instagram and Messenger DMs | FAQ, DM fallback, reply window | built, waiting for Meta permission (`instagram_manage_messages`, `pages_messaging`) |
| Convert | Lead follow-up (`lead_followup`) | Each lead until hand-over: missing details, ESAF, callers, reminders | qualification rules, message templates, callers | built |
| Measure | Ads watchdog (`ads_watchdog`) | Ad spend and cost per lead: pauses, budget moves, spend spikes, live ads with no leads, **the spend record** | CPL, fatigue and spend thresholds | built |
| Measure | Funnel ROI (`funnel_roi`) | Lead → application → CSP, cost per CSP, goal pace; alerts only when off track | outcome rows, CSV aliases (the goal is Goal Keeper's since phase 3) | built |
| Report | Reporter (`reporter`) | The only agent that sends reports (daily, weekly, tracker sheet) | sections, recipients, templates | built |
| Run | Ops watchdog (`ops_watchdog`) | System health: tokens, syncs, permissions, worker, and agents switched off while their data waits | fix links, thresholds | built |
| Run | Follow-through watchdog (`follow_through`) | Approvals that will expire unseen, named by agent | expiry window | built |

**(c) Boundaries fixed in phase 1.** Where two agents did one job, one now owns it:
1. **Applicant comments** belong to the Comment lead catcher. On Instagram and Facebook, a comment with the keyword
   intent `application` goes to it (`comment_owner()` in `engagement_responder.py`). The Engagement responder skips
   it and no longer creates a "lead" task. Questions on eligibility, products and location still get a public reply.
2. **Posting times** belong to the Weekly content calendar. Slot settings and rules are in `content_slots.py`. The
   Content scheduler uses the approved weekly plan's days, else the calendar's slot rule. Slot settings saved
   earlier on the scheduler are still read.
3. **Ad spend** belongs to the Ads watchdog: the spend-spike and no-leads alerts, and the spend reading stored in each
   run (`spendObservation`). The Ops watchdog stops watching spend. The Reporter reads the Ads watchdog's readings
   (its own older readings too).
4. **Reports** belong to the Reporter. Funnel ROI sends no weekly report; it alerts once a week only when the goal is
   behind pace (`offTrackMarginPct`). The Reporter's weekly email has a "Funnel and goal" section from its last run.
5. **Agents switched off while their data waits** are the Ops watchdog's job (weekly per agent). The Follow-through
   watchdog keeps only approvals about to expire, grouped by agent. Unanswered comments left its digest.
6. **Lead follow-up waits 24 h** after the lead catcher's private reply to the same Instagram handle before it messages
   that person. Assigning and hand-over still happen. Ad-form leads have no handle and cannot be linked.

**(d) Phase 2: each agent's own knowledge base (built).** A table `agent_knowledge` (`workspace_id`, `owner_agent_key`,
`kind` rule|template|faq|playbook|threshold|example, `key`, `body` jsonb, `version`, `status` draft|active|retired,
`source` seed|manual|learned, `created_by`, `approved_by`, timestamps). One active version per key. Only the owner agent
reads and changes its own entries. Each run records the `{id, version}` it used in `agent_runs.context_snapshot.kb`, so
a decision can be traced to the knowledge behind it. A tool `propose_kb_change` (always needs approval, own entries
only) closes the learning loop of §3 inside each agent; there is no central "learner" agent. Later (not built), leads
and posts record the action that created them.

How it is built:
- Migration `a6c2e8f4b1d9` (after `f3b9d1e5a7c4`): table `agent_knowledge`, unique `(workspace, owner, key, version)` and
  a partial unique index that allows one `active` row per `(workspace, owner, key)`.
- `app/agents/knowledge.py`: `ctx.knowledge` is owner-only. Every read is recorded as `{id, key, version}`, a foreign
  entry raises `KnowledgeOwnershipError`, and without a database it falls back to the agent's in-memory seed.
- Seeds: each agent's `knowledge_seed(saved_settings)`, added lazily (first run or first panel view) and idempotently
  (`source=seed`, `active`, v1; only keys never seen are added, manual and learned rows are never overwritten). The
  seed takes the workspace's current effective values, so day one behaves exactly as before. 65 entries over 13 agents:
  compliance_guard 16 rules, creative_studio 10 templates, engagement_responder 6, lead_followup 6, content_calendar 6
  pillars, ops_watchdog 5 fix links, content_scheduler 4, reporter 4, ads_watchdog 3 playbooks, follow_through 2,
  lead_catcher 1, campaign_planner 1, funnel_roi 1 (CSV column aliases).
- Settings keep switches, autonomy, schedule, limits, recipients and numeric thresholds (one place each). Text that
  was editable in settings moved to the KB: templates (engagement_responder, lead_followup, lead_catcher,
  creative_studio, content_scheduler, reporter) and the compliance rules. Those settings keys are hidden from the
  agent list and a PATCH that carries them gets 422.
- Runs store `context_snapshot.kb`; their actions get a "Knowledge used" evidence row. The AI path sees only the
  agent's own entries.
- `propose_kb_change` is in `SHARED_TOOLS` (each agent may change only its own entries; the runner refuses a foreign
  owner with `not_owner`). It always waits for approval, even at L2/L3, and needs `settings:manage` to approve.
  Execute activates the new version (`source=learned`) and retires the old one; undo re-activates the previous one.
- API `/agents/{key}/knowledge`: GET (read) lists active entries, history and pending proposals; POST (a person's edit,
  a new `manual` version approved by them), `/{id}/retire` and `/{id}/restore` need `settings:manage` and are audited
  (`AGENT_KNOWLEDGE_EDITED|RETIRED|RESTORED`). Another agent's entry answers 404.
- UI: a "Knowledge base" section in the agent's settings drawer, "Knowledge used" on run traces and action evidence,
  and a before/after card for `propose_kb_change` in the inbox.

Deviations from the plan above:
- Retiring an entry without an older version means the agent's code default applies for that key.
- The compliance rules are compliance_guard's KB; the other screens (New campaign, the Facebook composer) get them
  through the same `saved_rules` / `workspace_rules` service, which now reads that KB.
- The engagement responder's intent keywords stay in code (classifier, not editable knowledge).
- Existing production settings rows keep the old template keys; they are read once as the seed and then ignored and
  hidden.
- The new UI strings are not added to the i18n `keys.json` (as with the other agent screens); they show in English.

**(e) Enforcement (built).**
- `registry.SHARED_TOOLS = {notify, create_task, propose_kb_change}` (the last one since phase 2, own entries only). The first two only message the team; the third only proposes a change to the calling agent's own knowledge. Every other tool kind is declared by
  exactly one agent; `tool_owners()` raises `ToolOwnershipError` on an overlap, and `tests/test_agents_ownership.py`
  checks the real registry.
- The runner refuses a proposal whose tool is not the agent's (`not_owner`). It also refuses one that touches a
  comment or lead another agent acted on in the last 30 days (`claimed_by:<agent>`; target types
  `instagram_comment`, `facebook_comment`, `comment`, `lead`; proposed, approved, modified, executing or done
  actions). Refusals are counted (`counts.refused`) and listed in the run's decisions.
- Every notification and team task records the agent that sent it (`notifications.agent_key`, migration
  `f3b9d1e5a7c4`).

**(f) Autonomy path.** L1 (approve each) → L2 (low-risk steps automatic) → L3, one agent at a time. Only after its
golden cases pass and its drafts are almost always approved unchanged. Messages to people and money changes still
need approval until the owner lifts that per tool.

**(g) Meta blockers.** DM Responder needs `instagram_manage_messages` and `pages_messaging` (app review). Ad Launcher
needs `ads_management` (status not checked). Lead-form leads return 0 rows until the app mode and Leads Access are fixed.

**(h) Left out on purpose.** A competitor watcher, a crisis agent, and lead-form intake as its own agent (it is a
sync, not a decision).

**(i) Phases.** Phase 1 (built): the boundaries in (c) and the enforcement in (e). Phase 2 (built): the knowledge
bases in (d).
Phase 3 (built, 2026-12-25): the four agents in (b), and caption writing moved from the Content scheduler to the
Creative studio. See (j).

**(j) Phase 3: what was built.** All four new agents start switched off at L1. Messages to people and spending always
need approval (`requires_approval`, also at L3).
- **Goal Keeper** (`goal_keeper`, weekly Mon 08:30 IST, no tools). Its knowledge base holds `goal.revenue` (seeded once
  from Funnel ROI's saved goal settings) and `rule.targets`. Each run publishes the goal and this week's targets
  (spend, leads, applications, CSPs) in its run snapshot. Funnel ROI reads the goal from Goal Keeper's latest
  succeeded run, then from its own old saved values, then the default (`goalSource`). The Reporter's weekly email has
  a "This week's targets" section. A PATCH of `goalAmount`/`goalBasis`/`goalStart`/`goalEnd`/`valuePerCsp` on Funnel
  ROI gets 422 naming Goal Keeper.
- **Campaign planner's lead target** (2026-12-26). Campaign planner sizes its draft budgets from Goal Keeper's weekly
  lead target (`targets.weeklyLeads` of its latest succeeded run), then its own old saved `weeklyLeadGoal`, then the
  default 70 (`weeklyLeadGoalSource`: `goal_keeper` / `campaign_planner_saved` / `default`, also in the evidence).
  `weeklyLeadGoal` is hidden from its settings and a PATCH of it gets 422 naming Goal Keeper. Its panel shows the
  target and its source read-only (`GET /agents/campaign_planner/lead-target`). A target of 0 (the goal is reached)
  means no new drafts. When Goal Keeper's latest run has no target (the goal period ended or has not started, too few
  leads), its reason is shown in the panel and the run notes.
- **Link Keeper** (`link_keeper`, daily 09:00; `notify`, `create_task`). It reads the links in the last 7 days of other
  agents' actions, Ad Studio drafts, scheduled posts and outbound DMs. An apply link without the UTM tags from
  `rule.utm` becomes an alert; one that does not answer (HEAD, then GET) becomes a task. Both name the agent that
  used the link. Only hosts in `rule.apply_hosts` are requested. It never edits.
- **Ad Launcher** (`ad_launcher`, daily 10:00; `launch_campaign_draft`, `create_task`). It takes Campaign planner drafts
  a person approved and checks them against `rule.launch_checklist`: budget caps, targeting, picture, tracked link,
  compliance. A draft that passes becomes a launch proposal. The launch publishes through Ad Studio's
  `publish_live`, which creates everything PAUSED. A draft that fails becomes a task. Without `ads_management` it
  proposes nothing and publishes `waitingForPermission`.
- **DM Responder** (`dm_responder`, every 30 min and on a new DM; `send_dm_reply`). Webhook intake now stores DMs in
  `direct_messages`: minimal fields, deleted after 30 days, and only while the DM Responder is switched on and the
  messaging inbox (MESSAGING_ENABLED) is off. With the inbox on, the agent reads and writes the inbox copy instead
  (`app/agents/dm_store.py`), so each DM is stored once. It answers
  threads whose last message is inbound and within Meta's 24-hour window. Answers come from `faq.*` or
  `template.dm_fallback`, in the sender's language, and expire when the window closes. Threads that Lead follow-up or
  Lead catcher act on are claimed (`dm_thread` target) and skipped. Without the messaging permission it proposes
  nothing and publishes `waitingForPermission`.
- **Captions.** Migration `d5f1b7c3e9a2` re-owns the scheduler's `caption.*` entries to the Creative studio, renaming
  `template.repost` to `repost.template`. Manual edits and versions are kept. The scheduler's open proposals for
  those keys expire. The Creative studio reads the scheduler's published `waitingForCaption` slots and proposes
  `write_post_caption` from the templates, using AI only when none fits; a compliance hit falls back to the template.
  The scheduler uses only approved captions from the last 30 days. Without one, the slot waits and
  `post.caption_needed` wakes the Creative studio.
- **Ops watchdog.** It flags, weekly per agent: the DM Responder off while DMs arrive, the Ad Launcher off while
  approved drafts wait, the Creative studio off while posts wait for captions, Goal Keeper off while Funnel ROI or
  Campaign planner is on, and an enabled agent waiting for a Meta permission. The agent card shows "Waiting for Meta permission: X".
- Migrations: `c8e4a2f6b0d3` (table `direct_messages`, after `a6c2e8f4b1d9`) and `d5f1b7c3e9a2` (caption data). One head.

Deviations in phase 3:
- No agent reads another agent's knowledge base at runtime. Cross-agent data flows only through published run
  snapshots (`outputs.latest_output`) and action rows. The one-time seeds (Goal Keeper from Funnel ROI's settings,
  Creative studio from the scheduler's settings) and the caption migration copy values once.
- Goal Keeper does not read TARA/Kiosk targets yet; its targets come from NADIA's own funnel numbers.
- Link Keeper does not check links on pages outside NADIA, and makes no requests in tests unless given a mock transport.
- The DM Responder stores no sender name or profile, only the thread id (the sender's scoped id) and the text.
- The new UI strings are English only (not in `keys.json`).

## 3. Learning loop and evaluation
- Every decision feeds `agent_feedback`, and the metrics page shows the trend.
- **Golden set:** about 50–100 cases per agent (real lead conversations with known qualification, comments with known
  intent and good replies, ad-day snapshots with the right decision). `pytest -m agent_eval` runs them against a fake
  provider in CI and against the live provider on demand (opt-in, it costs tokens).
- **Prompt patches:** when a high-edit-distance pattern repeats, the agent proposes an instruction change. A person
  accepts it as a diff (the blueprint's "Drift and Repair hub"). This is a later phase.

## 4. Build order
1. **Phase 0:** harness, API, the Agents, Inbox, Activity and Metrics pages, plus `ops_watchdog` as the first real agent
   (needs no external access).
2. **Phase 1, built in parallel:**
   - (A) `lead_followup` + `funnel_roi`
   - (B) `engagement_responder` + `compliance_guard`
   - (C) `ads_watchdog` + `campaign_planner` + `creative_studio`
   - (D) `content_scheduler` + `reporter`
3. **Phase 2:** Meta webhooks (lead, comment and message events instead of polling), WhatsApp channel, Google Sheets
   tracker, prompt-patch review, and a per-agent promotion to L2/L3 after the metrics are in.

## 4a. AI: only for exceptions, through the owner's Claude subscription (owner decisions, 2026-12-03)

The owner wants this free, with no API key. NADIA uses the **Claude Code CLI** (`AI_PROVIDER=claude_cli`).
- **Laptop:** the CLI bundled with the desktop app, found automatically.
- **Server:** a small host bridge (`deploy/claude-bridge/`) running as user `mansi`.

The owner's own Claude Code work and DISHA use the same subscription, so its **5-hour usage limit is shared**. NADIA is built to be frugal:
- **Rules and templates do the regular work.** An agent asks AI only when its rules cannot handle a case:
  - `engagement_responder`: intent unknown, low confidence, or another script.
  - `lead_followup`: a free-text answer the rules cannot read.
  - `compliance_guard`: text that is neither a clear pass nor a clear block (AI adds a warning and never un-blocks).
  - `content_scheduler`: no caption template fits.
  - `creative_studio`: every template fails the guardrails.
  - `ops_watchdog`: off by default; it can explain an unknown error code.
- **Never AI:** `reporter`, `ads_watchdog`, `campaign_planner` and `funnel_roi`.
- **Model:** Haiku by default (`AI_MODEL=claude-haiku-5-5`, lightest on the limit). It can be switched to `claude-sonnet-4-6` globally or per agent (`aiModel`).
- **Limits:**
  - One call at a time (`AI_CLI_MAX_CONCURRENCY=1`).
  - `AI_HOURLY_CALL_LIMIT=20`, `AI_DAILY_CALL_LIMIT=200`, and a per-agent `aiDailyLimit` of 20.
  - Answers are cached for 7 days.
  - When a limit is hit, or the subscription reports its usage limit, the agent falls back to its template and says so. It never retries in a loop.
- **Privacy and control:**
  - Phone numbers, emails and Aadhaar-like numbers are masked before sending, and no tools or MCP servers are given to the model.
  - AI output still goes through `compliance_guard` and approval.
  - Each action shows "AI-assisted (model)" or "Template", plus the reason AI was asked.

## 5. What only the owner can provide
- **AI:** see 4a. On the laptop, set `AI_PROVIDER=claude_cli` in `backend/.env`. On the server, install the bridge as `mansi` and set `AI_CLI_BRIDGE_URL` and `AI_CLI_BRIDGE_TOKEN`.
- **WhatsApp Business:** Cloud API phone number ID and token, or access to AutoGMap's WhatsApp sender, plus the
  approved message templates for follow-ups outside 24 h.
- **Meta permissions:** `instagram_manage_messages` and `pages_messaging` (DMs), `ads_management` (pause and budget),
  `leads_retrieval`, and the Page permissions (App Review).
- **Funnel data:** the Kiosk/TARA outcome feed (CSV or an API endpoint and token).
- **Sign-off:** who approves which agent, plus the spend limits (max daily budget change, monthly cap).
- **Optional:** a Google Sheets service account for the tracker update.

## 6. How to add an agent (Phase 1 onwards)

The harness is in `backend/app/agents/`. An agent only reads data and proposes actions; tools do the work.

1. **Write the agent** in its own module, e.g. `app/agents/lead_followup.py`, subclassing `app.agents.base.Agent`:
   - metadata: `key`, `title`, `description`, `required_sources` (any of `ai`, `meta_ads`, `facebook_page`, `instagram`,
     `whatsapp`, `smtp`; checks live in `app/agents/sources.py`), `optional_sources`, `tools`, `default_schedule`
     (`every 15m`, `every 1h`, `daily 08:00`, `weekly mon 08:00`, IST), `default_autonomy`, `default_limits` (merged
     over `BASE_LIMITS` in `base.py`), `trigger_label`, `prompt_version`, `minutes_saved_per_action`;
   - set `implemented = True`;
   - `collect(ctx)` returns the **context snapshot**: plain JSON (ids, numbers, ISO times) read with `ctx.db` (already
     bound to the workspace, so the tenant filter applies). Put "no data" explanations in `snapshot["notes"]`;
   - `plan(ctx, snapshot)` returns `ProposedAction`s and should read only the snapshot (so evaluation can replay it).
     Give every action a stable `fingerprint` (same issue → same fingerprint) so it is not raised again inside
     `dedupe_hours`, a plain-language `rationale`, `evidence` rows (`{"label", "value", "source"}`), a `confidence`
     (0–1) and a `risk`;
   - AI: call `app.ai.service` (`AIGateway.generate` with a schema) only for wording or ranking; numbers come from the
     snapshot. Put `ai` in `required_sources` so the run is `skipped_not_configured` when `AI_PROVIDER=none`, and record
     tokens/cost on `ctx.run.ai_input_tokens`, `ai_output_tokens`, `ai_cost_usd`;
   - `golden_cases()` returns built-in evaluation cases (`{"name", "input": snapshot, "expected": {"fingerprints",
     "kinds", "absentFingerprints", "maxActions"}}`).
2. **Register it**: replace its stub class in `app/agents/registry.py` with an import of the new class (the key and
   order stay the same). Rows in `agents` are created lazily from the registry defaults for every workspace.
3. **Tools**: register each new tool in `app/agents/tools.py` (or a module imported there) with `register(Tool(...))`:
   `risk`, `permission` (the workspace permission a person needs to approve or undo it; at least `write`),
   `requires_approval=True` for messages to people and money changes (never auto-executed at any autonomy level),
   `run(ctx, payload)` returning a JSON result (put an `undo` record in it when the change can be reversed), `dry_run`,
   optional `undo(ctx, payload, undo)`, and `editable_fields` (what a person may edit in the inbox). Tools must wrap
   NADIA's own services and raise `ToolError` with a safe message on refusal.
   **One owner per tool (§2b):** list every tool kind the agent uses in its `tools`. A kind belongs to one agent only,
   unless it is in `registry.SHARED_TOOLS` (`notify`, `create_task`). If another agent already owns the job, change
   that agent instead of adding a second one. The runner refuses other agents' tools and targets (comments, leads)
   another agent acted on in the last 30 days.
4. **Events**: call `app.agents.emit("lead.created", ref, workspace_id=...)` where the event happens. In Phase 1 map
   events to agents in `app/agents/events.py` and queue `runner.enqueue_run(..., trigger="event", event_ref=ref)`.
5. **UI**: nothing to add for the generic screens (cards, inbox, activity, metrics read the API). Add any
   agent-specific settings to the settings drawer if the JSON editor is not enough. Add demo items to
   `frontend/src/data/agents.ts`.
6. **Tests**: copy the pattern of `backend/tests/test_agents_ops_watchdog.py` (real rows in → actions out, and
   "no data → no actions"); the harness itself is covered by `tests/test_agents.py`. `tests/test_agents_ownership.py`
   must pass: it fails when two agents declare the same tool.

## Phase 0 deviations

What Phase 0 built differently from section 1, and why:

- **Extra columns.** `agent_runs.requested_by`; `agent_actions.autonomy_level` (the level when proposed, so an L0
  suggestion stays non-executable), `fingerprint` (dedupe), `executed_at`; `agent_feedback.proposed_length`;
  `agent_eval_runs.provider/total/passed/failed/results`.
- **Extra endpoints.** `GET /agents/runs` (all agents, for the Activity timeline) and `POST /agents/actions/{id}/copy`
  (the implicit "copy" signal). `PATCH /agents/{key}` also takes `paused` / `pausedReason` (Pause/Resume button).
- **Kill switch** cancels open actions by setting them to `expired` with `result = {"cancelled": "kill_switch"}`
  (the action status list has no `cancelled`); queued runs become `cancelled`.
- **Not-built agents** (all but `ops_watchdog`) are listed with their metadata but cannot be enabled (409); a run ends
  `skipped_not_configured` with `error = "not_implemented_yet"`.
- **`ops_watchdog` starts enabled** (L2) because it only reads NADIA's own state and notifies; every other agent starts
  disabled. `reporter` defaults to L2 but stays off until it is built.
- **Spend spike.** Meta insights are stored as lifetime totals only (`date_preset=maximum`), so there is no daily spend
  table. Since 2026-12-25 `ads_watchdog` records the lifetime total in each run's snapshot (`spendObservation`) and
  compares the last 24 h against the 7-day daily average from its own earlier runs (and `ops_watchdog`'s older
  `metaAds.totalSpend` readings). It needs about 7 days of readings before it can fire.
- **Facebook Page tokens** have no stored expiry date, so only an already-expired Page (status `expired`) is reported,
  not "expiring soon".
- **`open_incident`** is not built (there is no incidents table); `ops_watchdog` only uses `notify`.
- **Quiet hours** hold back emails only; the in-app notification is still written.
- **Schedules** use a small readable syntax (`every 15m`, `daily 08:00`, `weekly mon 08:00`, IST) instead of cron.
- **Execution path.** With `REDIS_URL` set, Run now and approvals are queued to `nadia.agents.run` /
  `nadia.agents.execute_action` (the dispatcher picks the task from the id prefix `agr_` / `aga_`); without a broker
  they run inline in the request.
- **Audit** uses the existing `activity_events` category `ai` (adding an `agents` category would change a CHECK
  constraint); agents appear as system actors `agent-<key>` in `activity_actors`.
- **Evaluation.** Built-in golden cases live in code (`Agent.golden_cases()`); workspace cases come from
  `agent_eval_cases` (no API to create them yet). `ops_watchdog` is deterministic, so evaluation uses no AI provider.
- **Time saved** on the metrics page is an estimate: done actions × the agent's `minutes_saved_per_action`.
