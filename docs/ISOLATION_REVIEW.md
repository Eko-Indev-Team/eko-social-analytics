# Tenant isolation and route permission review — code-assisted (Batch 12, 20 Dec 2026)

**This is not the independent review that release gate 8 asks for.** The same assistant that wrote much of the code ran it,
using static scans and reading the code. It narrows what an independent reviewer has to look at; it does not replace one.

Code reviewed: `feat/gap-closure`, on top of `feat/release-readiness` (`a1e176e`).

## 1. Controls that already exist (with their tests)

| Control | Where | Test evidence |
|---|---|---|
| ORM tenancy filter: every SELECT / UPDATE / DELETE on a `WorkspaceOwned` model gets `workspace_id = :active`; cross-tenant flushes raise | `app/core/tenancy.py` | tenancy and live-isolation suites (`test_live_data_isolation.py` and others) |
| Every `/api/v1` route except an explicit public list answers 401 without a session | `tests/test_rbac.py::test_every_api_route_requires_authentication` (walks the OpenAPI schema, ≥ 121 operations) | CI |
| Role rules (viewer / editor / admin / owner) | `require(...)` dependencies | `tests/test_rbac.py` |
| Demo rows hidden from live workspaces | `DemoMixin` filter in `tenancy.py` | P0-4 tests |

## 2. What Batch 12 checked

1. **Mutating routes without a permission check.** A static scan of every `post/put/patch/delete` decorator in
   `app/api/routes/*.py` (127 routes) looked for `require(...)`, `.can(...)` or an explicit ownership or forbidden check in
   the decorator, the router or the function. 13 were flagged; all are reviewed below.
2. **SQL that bypasses the ORM filter.** Every `text(...)` statement and every Core `Model.__table__` statement outside
   `app/models` and migrations was read.

## 3. Findings

| # | Severity | Finding | Assessment |
|---|---|---|---|
| F-1 | Info | `auth.py`: login, signup, invitation accept, password forgot / check / reset are public; logout, password change and session revocation are for the signed-in user | By design. `revoke_session` matches the session to the caller's `user_id` and answers 404 otherwise (`services/auth.py`) |
| F-2 | Info | `webhooks.py` `POST /facebook`, `POST /instagram` have no session | By design: Meta's signature is verified (public-route list in `test_rbac.py`) |
| F-3 | Low | `POST /ads/studio/targeting` has no role dependency, so any signed-in member, viewers included, can call it | It only computes a targeting preview from the reference datasets: it writes nothing and calls no provider. Recorded so a reviewer can decide whether viewers should have it |
| F-4 | Low | `services/ads/attribution.py` `backfill()` runs a raw `UPDATE ads_leads … FROM ads_meta_ads` across **all** workspaces whenever it is called | Each lead is joined only to an ad of its own workspace (`a.workspace_id = l.workspace_id`), so no data crosses workspaces. But a call from one workspace's context also updates other workspaces' rows. Acceptable for a derived field; a reviewer may prefer a `workspace_id` parameter |
| F-5 | Info | 6 deliberate cross-workspace reads (`CROSS_WORKSPACE_OPTION`): grant-sharing counts, open revocations by grant hash, the stale-revocation sweeper, and duplicate Page / IG account checks | Each returns only counts, IDs or states, never another workspace's content. The sweeper re-binds each row's own workspace before changing it |
| F-6 | Info | Other raw SQL: `auth.py` platform workspace directory (platform admins only, names and member counts); `middleware.py` activity status update by event IDs; `core.py` campaign codes (explicit `workspace_id = :w`); `facebook/jobs.py` stale-job retirement by Page IDs the caller owns; advisory locks | No isolation issue found |

**No finding of High or Medium severity came out of this review.**

## 4. Not covered (left for the independent review)

- GET routes, role by role, beyond the existing RBAC tests.
- Celery workers and beat jobs, which run without a request: each binds a workspace itself.
- Frontend authorisation display; infrastructure, nginx and container hardening.
- Penetration testing, dependency supply chain beyond `npm audit` / `pip-audit`, and a secrets review of the server.
- Meta-side permission boundaries; these need live verification.
