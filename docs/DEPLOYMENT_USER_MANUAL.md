# EKO Project Deployment Manual

This manual is for developers joining EKO and platform admins onboarding an application. It explains the repository minimum, GitHub access, the PR-to-production flow, server setup and troubleshooting.

## Current platform status

The server-side build workflow is implemented for the `eko-social-analytics` pilot. The Rainbow deployment wrapper and `main` branch workflow are currently allowlisted/configured for this repository only. A new repository **cannot deploy just by adding the workflow or setting a variable**; a platform admin must onboard its path, runtime, route and wrapper allowlist first.

The pilot's `SERVER_SIDE_BUILD_ENABLED` repository variable is intentionally not enabled until the operator is ready to allow a deployment. Do not set it during onboarding unless the first production deploy is planned and the server prerequisites below have been checked.

## Roles

| Role | Responsibilities | Production access |
| --- | --- | --- |
| Developer | Work on a feature branch, open a PR, fix checks and respond to review | No server SSH, sudo, Docker or Rainbow credentials |
| Reviewer / maintainer | Review changes and approve or request revisions | GitHub review/merge permissions as assigned |
| `rainbow` Linux account | Accept the restricted deployment request and run the approved wrapper | No general-purpose shell/sudo or Docker-group membership |
| Platform admin | Onboard repos, maintain wrapper/Nginx/runtime config, backups and recovery | Server administration; keep changes audited |

GitHub records the PR author/reviewer. The server deployment audit records the GitHub actor, commit, repository and workflow run. `rainbow` is the Linux deployment identity; the wrapper is a separate root-owned script that Rainbow may invoke through a narrow sudo rule.

## 1. Join the organization

1. Use your own GitHub account and enable two-factor authentication.
2. Accept the invitation to the `Eko-Indev-Team` organization.
3. Ask an organization owner to add you to the `developers` team and grant that team access to the required repo.
4. Confirm that you can create a feature branch and open a PR. Developers do not need server access for routine deployment.

## 2. Minimum GitHub repository contents

Before production onboarding, the repository should contain at least:

```text
<repo>/
├── Dockerfile
├── docker-compose.yml
├── .dockerignore
├── .env.example
├── .gitignore
├── .github/
│   └── workflows/
│       ├── ci.yml
│       └── deploy.yml
├── deploy/
│   └── server/                 # admin-owned wrapper/bootstrap source, if repo-specific
├── docs/
│   ├── OPERATIONS.md           # deploy, rollback, backup/restore, troubleshooting
│   └── ENVIRONMENT.md          # environment variable reference
└── application source and tests
```

Minimum behavior/configuration:

- `Dockerfile` provides the app's production image build target(s); containers run as non-root where possible, and runtime secrets are not copied into images.
- `docker-compose.yml` describes app services, health checks, migration behavior and persistent data volumes. Only the web/reverse-proxy service may publish a host port, bound to loopback. Database, Redis and API stay on a private Docker network.
- Production config is read from the server runtime file, not committed. `.env.example` lists variable names and safe placeholders only; `.gitignore` excludes real `.env` files, dumps and uploaded/customer data.
- `.dockerignore` excludes `.git`, local environments, secrets, data, dependency caches and generated build output that should not enter the build context.
- `ci.yml` runs the project's lint, tests, migrations/schema validation, frontend checks, Docker/Compose validation and dependency/secret scanning on PRs and pushes.
- `deploy.yml` runs only on the protected default branch after merge; it checks out the exact commit, transfers a source archive to the server, and asks the restricted Rainbow wrapper to build/deploy it.
- Web health and API readiness endpoints are defined and documented. The pilot uses web `/healthz` and internal API `/ready`.
- Migrations are repeatable and documented. Schema changes should be backward-compatible for rollback where practical.
- `README.md` explains local development and links to the deployment and operations manuals.

The list is a platform onboarding contract, not a universal app template. A different stack must provide equivalent build, health, migration, secret and persistent-storage behavior.

## 3. Developer workflow for an onboarded repository

1. Clone the repo or update your local copy from `main`.
2. Create a descriptive branch, for example `feature/export-report`.
3. Make the change; do not commit production `.env`, credentials, database dumps or customer data.
4. Run the relevant local checks, commit and push the branch.
5. Open a PR targeting `main`, describe the change and verification steps, and request a maintainer review.
6. Wait for required CI checks and the required approving review. Fix failures/comments on the same branch.
7. A maintainer merges the PR. Do not push directly to `main`.
8. For a production-enabled, onboarded repo, GitHub Actions starts deployment. Watch the Actions run and confirm the app URL works; if it fails, send the run link, repo and commit SHA to the platform admin. Never send secret values.

## 4. What happens after merge

For a repository that is fully onboarded and enabled:

1. GitHub Actions checks out the exact merged commit and creates a source archive from tracked files.
2. It sends the archive over the protected SSH connection to the server and invokes the approved command as `rainbow`.
3. The root-owned wrapper validates the repository, commit, actor and run metadata; saves a versioned source release; and builds tagged Docker images on the server's local Docker engine. Production app images are not pushed to or pulled from GHCR.
4. The wrapper runs the configured migration and updates the application services.
5. It checks web health and internal API readiness, then updates/reloads the managed Nginx route and records the result.
6. On ordinary application/health failure, the wrapper attempts to restore the prior release. Database rollback is not assumed safe; follow the runbook and restore from backup when a migration/data change requires it.

Expected pilot URL: `https://indev.eko.in/eko-social-analytics/`. The server stores source releases, local images, app runtime config and persistent data. GitHub remains the source-of-truth for source code and review history. Keep encrypted database/upload backups off the production host.

## 5. One-time onboarding for a new repository — platform admin

Do these before enabling production deployment for that repo:

1. **Repository and governance:** create the repo under `Eko-Indev-Team`, assign the `developers` team, protect `main`, require PR review and required CI checks, and agree on a unique app slug/path such as `/new-app/`.
2. **Repo contract:** add the minimum files and behaviors in section 2. Set frontend base path/API path and app health/readiness endpoints for the chosen URL.
3. **Server wrapper:** add the repository to the root-owned wrapper allowlist with strict input validation. Do not accept caller-supplied arbitrary shell commands. Add safe source staging/release retention for the app.
4. **Runtime and data:** create `/srv/apps/<app-slug>/` and a protected runtime `.env` outside Git. Set unique credentials. Configure persistent database and upload storage, backup policy and restore runbook.
5. **Network and routing:** reserve a unique loopback web port through the platform allocation policy, add the managed Nginx path route, and keep API/database/Redis private. Avoid hard-coded host ports in the app Compose file.
6. **GitHub production environment:** configure the existing protected SSH secrets (`DEPLOY_HOST`, `DEPLOY_PORT`, `DEPLOY_SSH_KEY`, `DEPLOY_KNOWN_HOSTS`) at the production environment or approved organization scope. Do not copy secrets into the repository or manual.
7. **Enable gate last:** set repository variable `PRODUCTION_DEPLOY_ENABLED=true` and `SERVER_SIDE_BUILD_ENABLED=true` only after wrapper, runtime, route, backups and permissions are verified and the team is ready for the next main-branch merge to deploy.
8. **First release:** merge the first reviewed PR when ready. Monitor the workflow, verify URL/health/data persistence/audit record and confirm rollback instructions. Create the app's first in-app Owner account through the approved admin process.

### GitHub setting locations

- Repository variables: `Settings → Secrets and variables → Actions → Variables`.
- Production environment secrets: `Settings → Environments → production → Environment secrets`.
- The deploy workflow needs the four `DEPLOY_*` secrets above. GHCR credentials are not used by the server-side build flow.
- Repository variables are configured per repo. An org-level variable can be available to selected repositories, but it must be scoped carefully; making `SERVER_SIDE_BUILD_ENABLED=true` org-wide can unintentionally arm unrelated deployment workflows.

## 6. Manual vs automatic

| Manual / one-time | Automatic for an onboarded and enabled repo |
| --- | --- |
| Organization/team membership and PR approval/merge | Exact source commit transfer |
| First-time repo allowlist, server runtime and Nginx route | Server-side Docker image build |
| Production secrets and initial app Owner | Migration and application rollout |
| Backup policy and emergency data restore approval | Health/readiness checks, Nginx switch and audit entry |
| Deciding when to enable a new repo | Normal deployment failure rollback attempt |

## 7. Troubleshooting

- **Deploy job skipped:** check that both repository variables are exactly `true`, the ref is `main`, and the repo has completed server onboarding.
- **SSH/deploy connection failure:** have an admin verify production environment SSH secrets, server reachability and Rainbow's restricted sudo rule. Never paste key/password contents into an issue or chat.
- **Wrapper rejects repo:** the server allowlist has not been updated for that repository; this is an admin task.
- **Source transfer/build fails:** check Actions logs, server disk space and outbound access to Dockerfile base-image registries. GHCR is not the app image registry in this design.
- **Health/readiness fails:** stop repeated retries; send admin the Actions run and commit. Check application logs and migration state.
- **Data or migration issue:** do not delete volumes or run an improvised downgrade. Follow the operations runbook; restore approval belongs to the platform admin.

## Related docs

- [Operations runbook](OPERATIONS.md)
- [Security controls and limitations](SECURITY.md)
- [Environment variable reference](ENVIRONMENT.md)
- [Repository README](../README.md)
