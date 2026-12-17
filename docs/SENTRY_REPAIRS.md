# Production repair queue

Railway deploys development. Review and merge each draft manually. GitHub's
default branch is main, so close the private incident separately after checking
the deployed release in Sentry. No automated merge, resolution or rollback.

## Railway and Sentry

1. Create a dedicated **private** GitHub repository for incidents and add the
   label `codex-fix`. Use a dedicated bot and a fine-grained token limited to
   that repo with Issues read/write and Metadata read. Set
   `REPAIR_GITHUB_QUEUE=owner/private-repo` and `REPAIR_GITHUB_TOKEN` on Railway.
   The application repository is public. Draft PRs, branches, reviewer handles
   and tests there are public too. Use synthetic fixtures and only enable
   automatic draft publication if public patches are acceptable.
2. Configure a Sentry internal integration with the Alert Rule Action enabled.
   Use `https://web-development-04d2d7c6.up.railway.app/ops/sentry/`, its client secret as
   `SENTRY_REPAIR_SECRET`, the numeric project ID as `SENTRY_REPAIR_PROJECT_ID`
   and the organization slug as `SENTRY_REPAIR_ORG`. Keep SENTRY_DSN configured.
   Leave SENTRY_RELEASE unset to use Railway's full commit SHA.
3. Configure production issue alerts named exactly `codex-new` and
   `codex-regressed` for first seen and regression respectively. Send the
   integration action only for error/fatal. The baseline threshold is one
   occurrence. Set noise filters and action throttling in Sentry. A higher
   frequency trigger may fire after the first event, so verify rule semantics
   before combining conditions. The receiver trusts the signed rule names.
4. Deploy the migration via the usual Railway release process. Confirm the
   Procrastinate worker is running. Verify a controlled synthetic event before
   enabling normal traffic. Expect 202 for accepted or duplicate issue/SHA,
   204 for filtered events, 400 for malformed alerts, 403 for bad signature,
   404 when disabled. Sentry test payloads may lack production tags or SHA.
   Only a normalized report is saved. Check the private issue for the expected
   view and source line. Missing fields may appear as unknown.
5. The worker publishes one row per minute. Check unposted rows with
   `Repair.objects.filter(github_number=None).values("id","attempts","retry_at")`
   in the Django shell after importing Repair from apps.ops_console.models.
   After six attempts inspect GitHub for duplicates and correct credentials.
   If absent, reset attempts to 1 and retry_at to None for that row to retry
   with reconciliation. Clearing REPAIR_GITHUB_TOKEN pauses delivery.

## Trusted runner

Use one persistent host with Python 3.10+, Git identity, gh and Codex CLI.
Keep production secrets off it and keep its credentials out of the Cloud task.
Authenticate with gh, configure `gh auth setup-git`, and sign into Codex.
Grant access to read/comment on queue issues and create branches and PRs on
SkagitIan/Appertivo2027. Configure a Codex Cloud environment for this repo with
requirements.txt, an isolated test PostgreSQL database and no live provider keys.
Verify `codex cloud list --env "$REPAIR_CLOUD_ENV" --json` works after setting

- REPAIR_CLOUD_ENV to the registered Codex Cloud environment ID
- REPAIR_GITHUB_QUEUE to the same private repository
- REPAIR_AUTHOR to the dedicated issue bot login
- REPAIR_REVIEWER to your GitHub login without @
- REPAIR_DAILY_CAP to the maximum submissions per UTC day (default 1, 0 pauses new work)

Run `python scripts/repair_queue.py` to preview one prompt or see pending status.
One attempt can consume variable Codex credits. Configure account spending limits.
Run `python scripts/repair_queue.py --run` once to submit, then again to poll.
After verifying the CLI output on a controlled issue, schedule the latter command
every five minutes under the same user with a non-overlap lock. Protect runner
logs because they contain the private prompt. Monitor nonzero exits.

The experimental CLI must return a task_ID in stdout, a tasks list with id and
status, and a unified diff. The runner processes one pending job at a time.
It requests tests in Cloud and publishes a draft on a ready diff. It does
not independently certify test results. Review the task output, code, privacy
and checks before marking ready. Enable GitHub mention notifications.
The queue comment includes the task ID and draft link.

Back up ~/.appertivo-repairs.sqlite3. If submission is ambiguous inspect Cloud
before setting jobs.task for that issue number or deleting an unsubmitted row.
For failed, missing, stale or empty tasks, inspect the task manually and set
jobs.pr to 'skipped' to unblock further work. If a push succeeded but PR
creation failed, inspect the existing branch and open the draft manually
against development. Do not force-push. Keep the private queue limited to
trusted maintainers. Pause the runner to stop submissions and publication.

## Quick start for SkagitIan

Railway service `web` tracks development. The separate `Appertivo2027` service
serving appertivo.com tracks main. Only enable the bridge on web. For alerts
from main, use the production project's ID and confirm that only production
events have the production environment tag. Both services default to production
if SENTRY_ENVIRONMENT is unset. Set web to staging if they share a project.

From a trusted checkout on an always-on host, sign in using `gh auth login`,
`gh auth setup-git` and `codex login`. Configure Git author name and email.
Run these commands in order, replacing the environment ID.

```sh
python scripts/repair_queue.py --setup
export REPAIR_CLOUD_ENV=your_codex_cloud_environment_id
python scripts/repair_queue.py
python scripts/repair_queue.py --watch
```

Setup creates the private SkagitIan/Appertivo2027-repairs repository and label
using your GitHub login. The default author and reviewer are SkagitIan.
Override REPAIR_AUTHOR when using a separate bot token. A separate runner
account is recommended because GitHub can suppress self-mentions. Watch mode
runs every five minutes and exits on errors. Use a process supervisor with
restart on failure and persistent home storage. Use either watch mode or cron.

## Railway runner

Use the existing codex-repair-runner service in appertivo2027-dev / development.
Do not also run a local watcher. The two hosts would have independent job ledgers.
The runner has no public domain. Its SQLite ledger and Codex login live on /data.
Restrict Railway service, SSH, log and volume access to trusted administrators.
Use a dedicated Codex account with limited repository access where possible.

1. Open an interactive Railway SSH shell on codex-repair-runner. Run
   `sh /app/login.sh`. Follow the device verification prompt privately.
   Enable device code authorization in ChatGPT security settings if needed.
   This is a ChatGPT login, not an API key. Never send the code or auth file to others.
   The helper checks Cloud access and prints environments from recent tasks.
   If missing, find the environment ID in Codex Cloud settings for Appertivo2027.
2. Set REPAIR_CLOUD_ENV on the runner to that environment ID. Confirm it uses
   the correct repository and development branch, can run Django tests with
   PostgreSQL and has no production credentials. Set GH_TOKEN to a separate
   GitHub fine-grained token for SkagitIan/Appertivo2027 only with Contents
   and Pull requests read/write and Metadata read. Protect main and development
   against direct pushes by the token identity. The queue token is referenced
   from web.REPAIR_GITHUB_TOKEN and is used for queue operations only.
3. Keep REPAIR_ENABLED=false while applying settings. Verify the service logs
   report Cloud authentication and repository checks passed. These checks
   confirm read access. A real task and PR are needed to verify write access.
4. Set REPAIR_ENABLED=true and deploy the variable change when ready for paid
   attempts and public draft PRs. The poll runs on startup and every five minutes.
   The cap is one submission per UTC day. Setting REPAIR_ENABLED=false pauses
   submissions and publication. Already submitted Cloud tasks may still run.
   Review the first PR manually, verify tests, delivery of notifications and
   the base branch. GitHub may suppress notifications for your own mentions.
   A separate GitHub publisher identity avoids self-mentions.

The runner is deployed as a standalone upload. From a Railway CLI session
linked to this project run `sh scripts/railway_runner/deploy.sh` after changes.
Keep a single replica, ALWAYS restart, npm start, /data volume, CODEX_HOME=/data/codex,
RAILPACK_DEPLOY_APT_PACKAGES="python3 git gh ca-certificates libatomic1".
The CLI is pinned to 0.165.0 because 0.178.0 lacks the experimental cloud
subcommand. If authentication expires, repeat the interactive login.
If Cloud endpoints change, pause the service and verify compatibility first.
Review service logs for failures. Inspect /data/jobs.sqlite3 for ambiguous
submissions using the same recovery procedure described above.
