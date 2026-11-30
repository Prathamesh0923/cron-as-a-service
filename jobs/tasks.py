import logging
import uuid

from celery import shared_task
from django.conf import settings

from . import services
from .models import Execution, Job

logger = logging.getLogger(__name__)


@shared_task(name="jobs.tasks.run_job", ignore_result=True)
def run_job(job_id: int, trigger: str = Execution.Trigger.SCHEDULE, run_id: str | None = None, attempt: int = 1):
    """Run one attempt of a job; schedules the next attempt with exponential backoff on failure."""
    job = Job.objects.filter(pk=job_id).first()
    if job is None:
        logger.warning("Job %s no longer exists; skipping", job_id)
        return None
    if not job.enabled and trigger == Execution.Trigger.SCHEDULE:
        logger.info("Job %s is paused; skipping scheduled attempt", job_id)
        return None

    run_id = run_id or str(uuid.uuid4())
    execution = services.run_attempt(job, trigger=trigger, run_id=run_id, attempt=attempt)
    if execution.will_retry:
        run_job.apply_async(
            kwargs={"job_id": job_id, "trigger": trigger, "run_id": run_id, "attempt": attempt + 1},
            countdown=job.retry_delay(attempt),
        )
    return execution.pk


@shared_task(name="jobs.tasks.prune_executions", ignore_result=True)
def prune_executions():
    days = settings.CRON_SERVICE["EXECUTION_RETENTION_DAYS"]
    deleted = services.prune_executions(days)
    logger.info("Pruned %s executions older than %s days", deleted, days)
    return deleted
