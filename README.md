![Cron-as-a-Service](docs/card.png)

# Cron-as-a-Service

Register HTTP jobs with cron expressions. The service calls your URL on schedule and gives you
**automatic retries with exponential backoff**, **full execution history** and **failure / recovery
alerts** (email and webhooks).

## Features

- **HTTP jobs**: URL, method (GET/POST/PUT/PATCH/DELETE/HEAD), custom headers, request body, timeout,
  and the expected status codes (`2xx`, `200,201`, `200-299`, ...).
- **Cron schedules**: standard 5-field cron (`*/5 * * * *`) or aliases (`@hourly`, `@daily`, `@weekly`,
  `@monthly`, `@yearly`), each job in its own **timezone**. Invalid and never-firing expressions
  (e.g. `0 0 30 2 *`) are rejected.
- **Celery Beat scheduling**: each job is synced to its own `django-celery-beat` `PeriodicTask`.
  Creating, editing, pausing or deleting a job updates the schedule right away, with no beat restart.
- **Retries**: up to `max_retries` extra attempts, waiting `retry_backoff_seconds × 2^(attempt-1)` between them.
- **Execution history**: every attempt is stored with status code, response body (truncated), error,
  duration, trigger (schedule/manual) and a `run_id` that groups the attempts of one run.
  Old history is pruned every night.
- **Alerts**: after `alert_after_failures` failed runs in a row you get **one** alert (no spam), plus a
  **recovery** alert when the job succeeds again. Channels: email and/or a webhook that receives a JSON
  POST. The payload has a `text` field, so Slack and Mattermost incoming webhooks work as-is.
- **REST API** with token auth. Each user sees only their own jobs. Also: run now, pause/resume,
  per-job stats and a cron preview endpoint.
- **Django admin** for jobs and history, with a "Run selected jobs now" action.
- **SSRF guard**: job and webhook URLs that resolve to private, loopback or link-local addresses are
  blocked unless `CRON_ALLOW_PRIVATE_TARGETS=True`. Redirects are not followed.

## Tech stack

- Python 3.12, Django 5.2 (LTS), Django REST Framework
- Celery 5 + django-celery-beat (`DatabaseScheduler`)
- Redis as the Celery broker (self-hosted, free)
- SQLite by default
- `requests` for outbound HTTP

## Project layout

```
config/            settings, urls, celery app, tiny .env loader
jobs/
  models.py        Job and Execution
  cron.py          cron parsing / validation / next-run calculation
  scheduling.py    Job -> PeriodicTask sync (called from signals.py)
  runner.py        performs one HTTP attempt
  services.py      records attempts, decides retries, updates failure state, alerts
  alerts.py        email + webhook notifications
  tasks.py         Celery tasks: run_job, prune_executions
  views.py         REST API
  tests/           test suite
```

## Setup

Requirements: Python 3.12+, and Redis for real scheduling (`sudo apt install redis-server` or
`docker run -p 6379:6379 redis:7`).

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

cp .env.example .env              # then edit values (DEBUG on for local dev)

python manage.py makemigrations jobs   # creates jobs/migrations/0001_initial.py (first time only)
python manage.py migrate
python manage.py createsuperuser
python manage.py drf_create_token <your-username>   # prints your API token
```

## Running

Run these in three terminals (each with the venv activated):

```bash
python manage.py runserver                                   # API + admin at http://127.0.0.1:8000
celery -A config worker -l info                              # runs the HTTP calls and retries
celery -A config beat -l info                                # fires jobs on schedule (DatabaseScheduler is set in settings)
```

Without Redis you can set `CELERY_TASK_ALWAYS_EAGER=True` in `.env`. Then "run now" executes inline
in the web process, but scheduled runs still need beat and a worker.

Run a single job once, synchronously, with no worker:

```bash
python manage.py run_job_now <job_id>
```

## Example usage

```bash
TOKEN=<your token>
H="Authorization: Token $TOKEN"

# Create a job: POST to an endpoint every weekday at 09:00 Berlin time
curl -s -X POST http://127.0.0.1:8000/api/jobs/ -H "$H" -H "Content-Type: application/json" -d '{
  "name": "Daily report",
  "url": "https://httpbin.org/post",
  "method": "POST",
  "headers": {"Content-Type": "application/json"},
  "body": "{\"report\": \"daily\"}",
  "cron_expression": "0 9 * * 1-5",
  "timezone": "Europe/Berlin",
  "max_retries": 3,
  "retry_backoff_seconds": 30,
  "expected_status_codes": "2xx",
  "alert_email": "ops@example.com",
  "alert_webhook_url": "https://hooks.slack.com/services/XXX/YYY/ZZZ",
  "alert_after_failures": 2
}'
# -> {"id": 1, ..., "next_run_at": "2026-12-01T08:00:00Z"}

curl -s -X POST http://127.0.0.1:8000/api/jobs/1/run/ -H "$H"        # run now -> {"run_id": "...", "status": "queued"}
curl -s http://127.0.0.1:8000/api/jobs/1/executions/?status=failed -H "$H"   # history (filters: status, trigger, run_id)
curl -s http://127.0.0.1:8000/api/jobs/1/stats/ -H "$H"              # success rate, avg duration, ...
curl -s -X POST http://127.0.0.1:8000/api/jobs/1/pause/ -H "$H"
curl -s -X POST http://127.0.0.1:8000/api/jobs/1/resume/ -H "$H"
curl -s "http://127.0.0.1:8000/api/cron/preview/?expression=*/15%20*%20*%20*%20*&timezone=UTC&count=3" -H "$H"
```

### API reference

| Method | Path | Description |
|---|---|---|
| GET/POST | `/api/jobs/` | List (`?enabled=true`, `?alerting=true`) / create jobs |
| GET/PUT/PATCH/DELETE | `/api/jobs/{id}/` | Read / update / delete a job |
| POST | `/api/jobs/{id}/run/` | Trigger a run now (also works for paused jobs) |
| POST | `/api/jobs/{id}/pause/`, `/resume/` | Disable / enable the schedule |
| GET | `/api/jobs/{id}/executions/` | Attempt history for a job |
| GET | `/api/jobs/{id}/stats/` | Stats over the last 100 runs |
| GET | `/api/executions/` | All your executions (`?job=`, `?status=`, `?trigger=`, `?run_id=`) |
| GET | `/api/cron/preview/` | Next run times for `expression`, `timezone`, `count` |

Auth: `Authorization: Token <token>`, HTTP basic auth, or a session (browsable API at `/api/`).

### Alert webhook payload

```json
{
  "event": "job.failed",
  "text": "Job 'Daily report' failed 2 run(s) in a row. ...",
  "job": {"id": 1, "name": "Daily report", "url": "...", "method": "POST",
          "cron_expression": "0 9 * * 1-5", "consecutive_failures": 2},
  "execution": {"id": 42, "run_id": "...", "attempt": 4, "status": "failed",
                "status_code": 500, "error": "Unexpected status 500 (expected 2xx)",
                "finished_at": "2026-12-01T08:00:03+00:00"}
}
```

`event` is `job.failed` or `job.recovered`.

## Semantics worth knowing

- A **run** is one scheduled (or manual) trigger. It has up to `1 + max_retries` **attempts**. Failure
  counters and alerts work on runs, not on single attempts.
- As in Celery's `crontab`, day-of-month and day-of-week must **both** match. Day-of-week 0 is Sunday.
- Pausing a job also stops pending retries for scheduled runs.
- `3xx` responses fail unless you add them to `expected_status_codes` (redirects are not followed).

## Tests

```bash
python manage.py test
```

The tests mock all outbound HTTP and use Django's in-memory mail outbox. Celery runs in eager mode, so
neither Redis nor the network is needed.