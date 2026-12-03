# Appertivo2027

The local Django foundation for a future platform of practical AI tools for independent restaurant operators. This phase builds the reusable platform engine only; individual restaurant tools are intentionally out of scope.

## Local setup

Python 3.12 or newer and PostgreSQL 15 or newer are recommended. The current workspace has Python 3.14 and PostgreSQL 18 running locally.

1. Create and activate a virtual environment:

   ```powershell
   py -3.12 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install --upgrade pip
   pip install -r requirements.txt
   ```

2. Copy `.env.example` to `.env` only if `.env` does not already exist. Add local PostgreSQL credentials and provider keys there. Keep `.env` private; it is ignored by Git. Set provider model names after checking the provider accounts and current API docs. Model names and pricing are intentionally not hard-coded.

3. Add the database name, role, password, and port to `.env`. PostgreSQL 18 is currently running locally on port 5432. Create a local database and role if they do not already exist. For example, in `psql` as a PostgreSQL administrator:

   ```sql
   CREATE ROLE appertivo LOGIN CREATEDB PASSWORD 'replace-this-password';
   CREATE DATABASE appertivo2027 OWNER appertivo;
   ```

   `CREATEDB` is needed for Django's local test database. Keep this role local; use a least-privilege production role in Railway.

4. Apply migrations and create an admin login:

   ```powershell
   python manage.py migrate
   python manage.py createsuperuser
   ```

5. Start Django:

   ```powershell
   python manage.py runserver
   ```

   Open `http://127.0.0.1:8000/` for the homepage and `http://127.0.0.1:8000/admin/operations/` for the admin operations dashboard.

## AI configuration

All model requests go through `apps.ai_engine.services.gateway.AIGateway`. Provider API keys are environment variables; only provider toggles, model selection, timeouts, routing rules, and token pricing may be stored in the database. Add model names and per-million-token rates from current official provider pages. A missing cost rate is recorded as unknown rather than guessed.

## Current integrations

Google Places API (New) supports restaurant autocomplete, Place Details, and bounded Text Search with configurable field masks, snapshots, request logs, and cache expiry. Outscraper supports bounded review retrieval and normalized review records without retaining reviewer names or new raw payloads. Calls are made from service classes, never from page rendering.

For local Phase 1 work, `APPERTIVO_INTERNAL_TOOL_MODE=true` and `PLACES_STORE_RAW_RESPONSES=true` allow the internal staff tool to save the Google Places response for inspection. The exact autocomplete, Text Search, and Place Details masks are documented in [the Phase 1 notes](docs/competitive_analysis_phase_1.md). Set internal mode to `false` before production and create reviewed provider policies in Django admin.

## Restaurant intelligence Phase 1

The staff research workspace is at `/staff/research/`. Its workflows use the existing restaurant, provider, AI, and activity infrastructure. Provider content permissions are managed in Django admin under **Provider data policies** and default to blocked. Storing provider content requires an explicit retention period; research jobs also require a finite budget and known cost configuration.

```powershell
python manage.py run_research_job <job-id>       # dry run
python manage.py run_research_job <job-id> --live
python manage.py test_live_acceptance             # Skagit River Brewery dry run
python manage.py purge_expired_intelligence
```

See [Phase 1 implementation notes](docs/competitive_analysis_phase_1.md) for the current workflow boundaries, data model, provider safeguards, and known gaps. No live acceptance run is made automatically.

## Checks

```powershell
python manage.py check
python manage.py test
python manage.py makemigrations --check --dry-run
```

The project test suite currently covers foundational behavior only; integrations require credentials for live requests, and automated tests must use mocked HTTP/provider clients.

## Later Railway deployment

Use a Railway PostgreSQL service and set Django, database, provider, storage, and host settings as Railway variables. Set `DJANGO_DEBUG=false`, use a unique strong `DJANGO_SECRET_KEY`, configure `ALLOWED_HOSTS`, add secure proxy/HTTPS settings, and add a production WSGI server and static-file collection before the first deployment. This phase deliberately does not add deployment automation or production infrastructure.
