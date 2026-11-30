"""Run attempts, record history, decide on retries and trigger alerts."""
import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from . import alerts
from .models import Execution, Job
from .runner import perform_request

logger = logging.getLogger(__name__)


def run_attempt(job: Job, *, trigger: str, run_id, attempt: int, allow_retry: bool = True) -> Execution:
    """Make one HTTP attempt and store it. Finalises the run when no retry will follow."""
    started_at = timezone.now()
    result = perform_request(job)
    will_retry = (not result.success) and allow_retry and attempt <= job.max_retries
    execution = Execution.objects.create(
        job=job,
        run_id=run_id,
        attempt=attempt,
        trigger=trigger,
        status=Execution.Status.SUCCESS if result.success else Execution.Status.FAILED,
        will_retry=will_retry,
        status_code=result.status_code,
        response_body=result.response_body,
        error=result.error,
        duration_ms=result.duration_ms,
        started_at=started_at,
        finished_at=timezone.now(),
    )
    logger.info(
        "Job %s run %s attempt %s: %s%s",
        job.pk, run_id, attempt, execution.status, " (will retry)" if will_retry else "",
    )
    if not will_retry:
        finalize_run(job.pk, execution)
    return execution


def finalize_run(job_id: int, execution: Execution) -> str | None:
    """Update failure counters and send alerts. Returns the alert event sent, if any."""
    event = None
    with transaction.atomic():
        job = Job.objects.select_for_update().get(pk=job_id)
        job.last_run_at = execution.finished_at
        job.last_status = execution.status
        if execution.status == Execution.Status.SUCCESS:
            if job.is_alerting:
                event = alerts.RECOVERED
            job.consecutive_failures = 0
            job.is_alerting = False
        else:
            job.consecutive_failures += 1
            if job.consecutive_failures >= job.alert_after_failures and not job.is_alerting:
                job.is_alerting = True
                event = alerts.FAILED
        job.save(update_fields=["last_run_at", "last_status", "consecutive_failures", "is_alerting", "updated_at"])
    if event:
        # Sent after commit so a slow channel never holds the row lock.
        alerts.send_alert(event, job, execution)
    return event


def prune_executions(days: int) -> int:
    cutoff = timezone.now() - timedelta(days=days)
    deleted, _ = Execution.objects.filter(started_at__lt=cutoff).delete()
    return deleted


def job_stats(job: Job, last_n: int = 100) -> dict:
    """Stats over the last ``last_n`` finished runs (final attempt of each run)."""
    finals = list(
        job.executions.filter(will_retry=False).order_by("-started_at").values("status", "duration_ms", "attempt")[:last_n]
    )
    total = len(finals)
    succeeded = sum(1 for e in finals if e["status"] == Execution.Status.SUCCESS)
    return {
        "runs": total,
        "succeeded": succeeded,
        "failed": total - succeeded,
        "success_rate": round(succeeded / total * 100, 2) if total else None,
        "avg_duration_ms": round(sum(e["duration_ms"] for e in finals) / total) if total else None,
        "runs_needing_retries": sum(1 for e in finals if e["attempt"] > 1),
        "consecutive_failures": job.consecutive_failures,
        "is_alerting": job.is_alerting,
    }
