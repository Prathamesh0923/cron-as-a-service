"""Keep each Job in sync with a django-celery-beat PeriodicTask."""
import json

from django_celery_beat.models import CrontabSchedule, PeriodicTask

from . import cron

RUN_TASK_NAME = "jobs.tasks.run_job"


def periodic_task_name(job) -> str:
    return f"cron-job-{job.pk}"


def sync_periodic_task(job) -> PeriodicTask:
    fields = cron.parse(job.cron_expression)
    schedule, _ = CrontabSchedule.objects.get_or_create(
        minute=fields.minute,
        hour=fields.hour,
        day_of_month=fields.day_of_month,
        month_of_year=fields.month_of_year,
        day_of_week=fields.day_of_week,
        timezone=job.timezone,
    )
    task, _ = PeriodicTask.objects.update_or_create(
        name=periodic_task_name(job),
        defaults={
            "task": RUN_TASK_NAME,
            "crontab": schedule,
            "interval": None,
            "args": json.dumps([job.pk]),
            "kwargs": json.dumps({"trigger": "schedule"}),
            "enabled": job.enabled,
            "description": f"HTTP {job.method} {job.name}",
        },
    )
    if job.periodic_task_id != task.pk:
        type(job).objects.filter(pk=job.pk).update(periodic_task=task)
        job.periodic_task_id = task.pk
    return task


def remove_periodic_task(job) -> None:
    PeriodicTask.objects.filter(name=periodic_task_name(job)).delete()
