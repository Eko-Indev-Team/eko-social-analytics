# EKO Developer Deployment Manual

This guide explains how an EKO developer gets access, changes an application, and deploys it safely. The production pilot is `eko-social-analytics`; the same developer workflow is intended for future EKO repositories.

## Important current limitation

The pilot repository deploys automatically after a reviewed merge to `main`. New repositories are **not self-service yet**: the server wrapper currently allowlists `Eko-Indev-Team/eko-social-analytics`, and the build workflow contains this app's path. A platform administrator must onboard each new repository before its first production deployment. Do not copy the pilot workflow and enable production deployment for a new app until that onboarding is complete.

## Who does what

| Person or identity | Responsibility | Must not do |
| --- | --- | --- |
| Developer | Work in a feature branch, open a PR, address review comments | Use production SSH, sudo, Docker, or Rainbow credentials |
| Reviewer / maintainer | Review code and approve or request changes | Put secrets in PR comments or code |
| `eko-deploy-bot` GitHub account | Read private GHCR images during deployment | Be used as a human developer account |
| `rainbow` Linux account | Invoke the approved deployment wrapper | Get general sudo or Docker-group access |
| Platform administrator | Onboard repos, configure secrets/runtime, handle recovery | Share credentials in chat or commit production `.env` files |

`eko-deploy-bot` and `rainbow` are different identities. Deployment audit records retain the GitHub actor, commit, repository and workflow run ID.

## 1. Get developer access

1. Use your own GitHub account. Do not share accounts.
2. Enable two-factor authentication on your GitHub account.
3. Accept the invitation to the `Eko-Indev-Team` organization.
4. Ask an organization owner to add you to the `developers` team and grant that team access to the repository you will work on.
5. Confirm that you can open the repository and create a feature branch. You do not need server access to deploy.

## 2. Start work on an existing onboarded project

1. Open the project repository on GitHub and copy its clone URL.
2. Clone it once, then enter the project directory:

   ```bash
   git clone <repository-url>
   cd <repository-directory>
   ```

   If you already have a local clone, update it with `git switch main` and `git pull`.
3. Create a descriptive feature branch, for example `feature/report-export` or `fix/login-timeout`:

   ```bash
   git switch -c feature/report-export
   ```

4. Make the change locally and run the checks relevant to it. Do not add production `.env` files or credentials.
5. Commit and push the branch:

   ```bash
   git add <changed-files>
   git commit -m "Describe the change"
   git push -u origin feature/report-export
   ```

6. Open a pull request targeting `main`. Explain what changed and how a reviewer can verify it.
7. Wait for all required CI checks and at least one approving review. Fix failures or review comments on the same branch and push again.
8. A maintainer merges the PR after approval and required checks pass. Watch the Actions tab for the deployment result and verify the app URL.

Do not push directly to `main`; branch protections require PR review.

## 3. What happens automatically after merge

For an onboarded repository, merging to `main` starts the deployment workflow:

1. CI checks backend, frontend, Docker configuration, dependencies and secrets.
2. GitHub Actions builds immutable API and web images and publishes them to private GHCR packages.
3. The workflow connects to the server as `rainbow` and invokes the restricted deployment wrapper. It transfers the GHCR read token for that run without storing it permanently on the server.
4. The wrapper validates the repository and release, pulls the images, allocates/uses a loopback web port, runs database migrations, and starts the app services.
5. It checks web `/healthz` and API `/ready`, updates the managed Nginx route, and writes an audit record.
6. If deployment verification fails, the wrapper attempts to restore the previous release.

The project URL follows `https://indev.eko.in/<app-name>/`. For the pilot it is [https://indev.eko.in/eko-social-analytics/](https://indev.eko.in/eko-social-analytics/). After a successful run, check the deployment job is green, open the URL, and confirm the app loads. If it fails, use the troubleshooting section below and contact the platform administrator with the run link and commit SHA.

## 4. First-time setup for a new repository

These steps are for a platform administrator and the project owner. Developers should not create production routes or server configuration themselves.

1. Create the repository under `Eko-Indev-Team`, assign the developers team, and apply the protected `main` branch ruleset.
2. Agree on a unique lowercase app name and URL path, such as `eko-new-app` and `/eko-new-app/`.
3. Add the standard Docker build targets and deployment manifest. Keep database, Redis and API ports private; publish only the web container on a loopback port.
4. Configure frontend base path, API path, health endpoints and production public URL for that app.
5. Add the repository to the root-owned server deployment wrapper's allowlist and add its managed Nginx route. Reserve no fixed host port in the app compose file; the wrapper allocates one from the managed range.
6. Create `/srv/apps/<app-name>/.env` on the server with unique production values. Keep it owned by `rainbow`, mode `0600`, and outside Git. Back up and rotate secrets using the operations runbook.
7. Configure the GitHub `production` environment secrets for SSH and private GHCR access. Use the `eko-deploy-bot` account with package read permission; never paste its token into a PR, issue or chat.
8. Set the repository variable `PRODUCTION_DEPLOY_ENABLED=true` only after the server bootstrap, workflow, runtime file, package access and route are ready.
9. Merge the initial reviewed PR, monitor the GitHub Actions deployment, and verify the new URL, liveness/readiness, migration, worker and scheduler.
10. Create the application's first Owner account through the approved platform-admin procedure; then invite other in-app users through the app's own access flow.

Until this onboarding is complete, a new repository can run CI and build images, but it is not authorized to deploy to production. The current wrapper is specifically allowlisted for `eko-social-analytics`; extending it safely is a platform-admin change.

## 5. Secrets and package access

- Keep production variables in the server runtime file, not in Git, Docker build arguments, frontend `VITE_*` settings or PR text.
- Keep GHCR packages private. The repository's GitHub Actions access to each package should be **Write** so it can publish images; do not grant Admin to the workflow unless a documented need requires it.
- `GHCR_USERNAME` and `GHCR_READ_TOKEN` are GitHub production environment secrets for the deployment identity. The token should have only `read:packages` and a set expiry.
- Do not put the GHCR token on the server permanently. The deployment workflow passes it to the wrapper over SSH stdin; the wrapper keeps Docker auth in a temporary root-only directory and removes it at exit.
- Only platform administrators configure SSH secrets, package permissions and server `.env` files.

## 6. If a check or deployment fails

1. Open the failed check in the PR or Actions run and read the first actionable error.
2. For a CI failure, fix the code/configuration on the PR branch and push an update.
3. If deployment is **skipped**, ask a platform administrator to confirm the repository variable and production environment configuration.
4. If GHCR reports `unauthorized` or `not found`, ask an administrator to verify private package Read access for `eko-deploy-bot`, package Actions Write access, and the production `GHCR_READ_TOKEN` secret.
5. If `/healthz` or `/ready` fails, do not retry repeatedly. Send the repository, commit SHA, workflow run link and error text to the platform administrator; do not include secret values.
6. The wrapper attempts automatic rollback when health/readiness checks fail. Database migration rollback or restore is an administrator task because it can affect production data.

## 7. What developers can do without manual server intervention

For an already onboarded repository, the developer flow ends at PR review and merge. Build, image publishing, deployment, migration, health checks, Nginx route update, audit logging and normal failure rollback are automated. First-time repository onboarding, application secrets, first Owner account creation and emergency data recovery remain administrator tasks.

## Related documents

- [Operations runbook](OPERATIONS.md)
- [Security controls and limitations](SECURITY.md)
- [Environment variable reference](ENVIRONMENT.md)
