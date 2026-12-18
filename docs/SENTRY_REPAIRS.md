# Production repair queue

Railway web deploys development after each merge. GitHub's
default branch is main, so close the private incident separately after checking
the deployed release in Sentry. Production promotion, resolution and rollback remain manual.

## Railway and Sentry

1. Create a dedicated **private** GitHub repository for incidents and add the
   label `codex-fix`. Use a SkagitIan fine-grained token limited to
   that repo with Issues read/write and Metadata read. Set
   `REPAIR_GITHUB_QUEUE=SkagitIan/Appertivo2027-repairs` and `REPAIR_GITHUB_TOKEN` on Railway.
   The application repository is public. Draft PRs, branches, reviewer handles
   and tests there are public too. Use synthetic fixtures and only enable
   automatic PR publication if public patches are acceptable.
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


## Railway worker

The dedicated codex-repair-runner runs in appertivo2027-dev / development.
The web service hosts the webhook. The separate Appertivo2027 service on
appertivo.com deploys main. Merging a repair into development updates web only.
Set SENTRY_ENVIRONMENT=staging on web to separate events in the shared project.

The worker reads up to 100 open codex-fix issues authored by SkagitIan in
SkagitIan/Appertivo2027-repairs every five minutes. Only reports in the
bridge format qualify. It checks out public development and gives codex exec
the sanitized diagnosis and one referenced Python source file. It uses the
saved ChatGPT login. No Cloud environment ID or Cloud task is involved.
The old scripts/repair_queue.py Cloud watcher is obsolete. Do not run it in
parallel. The deployed worker imports its GitHub command helpers only.

The model receives neither GitHub token in its environment. It returns an
exact replacement and a new regression test. The runner compiles the proposal
and runs the regression before and after the change, then manage.py check.
The test account has no GitHub credentials or production database access.
A seccomp filter denies internet sockets. PostgreSQL runs in a disposable
directory with local Unix sockets only. This is process isolation on the
worker host. Never add production credentials to this service.

Only one Python source file under apps/ and one test module can be published.
Unknown locations, oversized files, missing reproductions and failed checks
require human review. Real cases may need more context than a sanitized frame.
PRs are public and target development. With REPAIR_AUTO_MERGE=true the
runner also runs the affected Django app's tests in a fresh database. If
these tests pass, it opens a ready PR and checks GitHub's merge status for
up to about a minute. It checks the source and target repository, branches,
tested head and base, single commit and two changed files. It submits a
GitHub merge request pinned to the tested head only for a clean open PR.
A concurrent change to the base after the final check is still possible.
GitHub branch rules continue to apply. The worker never targets main.

An unavailable or failing app suite leaves a draft. A blocked merge or
changed revision requires review. The worker never scans other PRs for
merging. The full repository suite is not run on every repair. Check web
after merging and promote to main separately if appropriate.
A private issue comment follows on the next poll. GitHub can suppress
self-mentions, so watch both repositories or use a separate publisher account.

## Operations

Keep a single replica with restart ALWAYS, npm start, no public domain, and
a persistent /data volume. Use the project-linked Railway CLI and run
`sh scripts/railway_runner/deploy.sh` for a standalone upload. The service
does not deploy from the application branch. Set these runner variables only.

- CODEX_HOME=/data/codex. For interactive renewal use `sh /app/login.sh`
  in the runner console. Never copy the device code or login file into logs.
- REPAIR_QUEUE_TOKEN references web.REPAIR_GITHUB_TOKEN for private issues.
- GH_TOKEN is scoped to the application repo with Contents and Pull requests
  read/write, Metadata read. Protect main and development with branch rules.
- RAILPACK_DEPLOY_APT_PACKAGES is `python3 python3-venv git gh ca-certificates libatomic1 libseccomp2 postgresql-17`.
- REPAIR_AUTO_MERGE=true enables development merges. Set false and redeploy
  to return new repairs to draft-only mode. Existing PRs are unaffected.
- REPAIR_ENABLED=true enables repairs. Set false to pause. REPAIR_DAILY_CAP=1
  allows one attempt per UTC day. Zero stops new jobs and notifications.
  A failed or interrupted reservation counts toward the cap.

After an empty-volume installation, authenticate and set REPAIR_ENABLED=false,
REPAIR_PROBE=true to run one real Codex call on a synthetic fixture. It uses
the day's attempt and never publishes. Confirm the synthetic regression passed,
then unset REPAIR_PROBE and set REPAIR_ENABLED=true. Each restart runs an
offline fixture, database-backed Django tests and a dry-run push. Confirm
'Active' and 'Queue checked' in the logs. A green deployment status alone
does not prove polling started.

Preserve /data/local-fixes.sqlite3 across releases. The attempts table stores
the issue number, UTC day, outcome and notification flag. Row 0 records the
synthetic probe. If startup fails, check logs, package compatibility, login
and tokens. A failed issue is consumed once. Check for an existing branch
or PR before manually retrying. On interrupted publication, review the
codex/repair-* branch and open the draft manually if needed. Never force push.
