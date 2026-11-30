import uuid

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from . import cron


class Job(models.Model):
    class Method(models.TextChoices):
        GET = "GET"
        POST = "POST"
        PUT = "PUT"
        PATCH = "PATCH"
        DELETE = "DELETE"
        HEAD = "HEAD"

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="cron_jobs")
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)

    # What to call
    url = models.URLField(max_length=2048)
    method = models.CharField(max_length=10, choices=Method.choices, default=Method.GET)
    headers = models.JSONField(default=dict, blank=True)
    body = models.TextField(blank=True)
    timeout_seconds = models.PositiveIntegerField(default=30, validators=[MinValueValidator(1), MaxValueValidator(300)])
    expected_status_codes = models.CharField(
        max_length=100, default="2xx", help_text='e.g. "2xx", "200,201", "200-299"'
    )

    # When to call
    cron_expression = models.CharField(max_length=120, help_text='5-field cron, e.g. "*/5 * * * *", or @hourly')
    timezone = models.CharField(max_length=64, default="UTC")
    enabled = models.BooleanField(default=True)

    # Retries
    max_retries = models.PositiveSmallIntegerField(default=3, validators=[MaxValueValidator(10)])
    retry_backoff_seconds = models.PositiveIntegerField(
        default=30, validators=[MaxValueValidator(3600)], help_text="Base delay; doubles each retry."
    )

    # Alerts
    alert_email = models.EmailField(blank=True)
    alert_webhook_url = models.URLField(max_length=2048, blank=True)
    alert_after_failures = models.PositiveSmallIntegerField(
        default=1, validators=[MinValueValidator(1)], help_text="Alert after this many consecutive failed runs."
    )

    # Runtime state (updated by the worker)
    consecutive_failures = models.PositiveIntegerField(default=0)
    is_alerting = models.BooleanField(default=False)
    last_run_at = models.DateTimeField(null=True, blank=True)
    last_status = models.CharField(max_length=20, blank=True)

    periodic_task = models.OneToOneField(
        "django_celery_beat.PeriodicTask", null=True, blank=True, on_delete=models.SET_NULL, related_name="cron_job"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Fields the worker updates; saving only these must not resync the beat schedule.
    RUNTIME_FIELDS = frozenset(
        {"consecutive_failures", "is_alerting", "last_run_at", "last_status", "periodic_task", "updated_at"}
    )

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.name} ({self.cron_expression})"

    def next_run_at(self):
        if not self.enabled:
            return None
        try:
            runs = cron.next_runs(self.cron_expression, self.timezone)
        except cron.CronError:
            return None
        return runs[0] if runs else None

    def retry_delay(self, attempt: int) -> int:
        """Seconds to wait before attempt ``attempt + 1`` (exponential backoff)."""
        return self.retry_backoff_seconds * (2 ** (attempt - 1))


class Execution(models.Model):
    class Status(models.TextChoices):
        SUCCESS = "success"
        FAILED = "failed"

    class Trigger(models.TextChoices):
        SCHEDULE = "schedule"
        MANUAL = "manual"

    job = models.ForeignKey(Job, on_delete=models.CASCADE, related_name="executions")
    run_id = models.UUIDField(default=uuid.uuid4, db_index=True, help_text="Groups all attempts of one run.")
    attempt = models.PositiveSmallIntegerField(default=1)
    trigger = models.CharField(max_length=10, choices=Trigger.choices, default=Trigger.SCHEDULE)
    status = models.CharField(max_length=10, choices=Status.choices)
    will_retry = models.BooleanField(default=False)
    status_code = models.PositiveSmallIntegerField(null=True, blank=True)
    response_body = models.TextField(blank=True)
    error = models.TextField(blank=True)
    duration_ms = models.PositiveIntegerField(default=0)
    started_at = models.DateTimeField()
    finished_at = models.DateTimeField()

    class Meta:
        ordering = ["-started_at", "-id"]
        indexes = [models.Index(fields=["job", "-started_at"])]

    def __str__(self):
        return f"{self.job.name} #{self.attempt} {self.status} @ {self.started_at:%Y-%m-%d %H:%M:%S}"
