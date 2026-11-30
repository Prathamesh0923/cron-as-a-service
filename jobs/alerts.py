"""Failure / recovery notifications via email and generic (Slack-compatible) webhooks."""
import logging

import requests
from django.conf import settings
from django.core.mail import send_mail

from .netguard import BlockedTargetError, check_target

logger = logging.getLogger(__name__)

FAILED = "job.failed"
RECOVERED = "job.recovered"


def _summary(event: str, job, execution) -> tuple[str, str]:
    if event == FAILED:
        subject = f"[cron] Job '{job.name}' is failing"
        detail = execution.error or f"HTTP {execution.status_code}"
        text = (
            f"Job '{job.name}' failed {job.consecutive_failures} run(s) in a row.\n"
            f"Request: {job.method} {job.url}\n"
            f"Last error: {detail}\n"
            f"Attempts in last run: {execution.attempt}"
        )
    else:
        subject = f"[cron] Job '{job.name}' recovered"
        text = f"Job '{job.name}' succeeded again (HTTP {execution.status_code}).\nRequest: {job.method} {job.url}"
    return subject, text


def build_payload(event: str, job, execution) -> dict:
    _, text = _summary(event, job, execution)
    return {
        "event": event,
        "text": text,  # lets Slack/Mattermost incoming webhooks render it directly
        "job": {
            "id": job.pk,
            "name": job.name,
            "url": job.url,
            "method": job.method,
            "cron_expression": job.cron_expression,
            "consecutive_failures": job.consecutive_failures,
        },
        "execution": {
            "id": execution.pk,
            "run_id": str(execution.run_id),
            "attempt": execution.attempt,
            "status": execution.status,
            "status_code": execution.status_code,
            "error": execution.error,
            "finished_at": execution.finished_at.isoformat(),
        },
    }


def send_alert(event: str, job, execution) -> dict:
    """Send an alert on every configured channel. Returns {channel: ok} for logging/tests."""
    subject, text = _summary(event, job, execution)
    outcome: dict[str, bool] = {}

    if job.alert_email:
        try:
            send_mail(subject, text, settings.DEFAULT_FROM_EMAIL, [job.alert_email])
            outcome["email"] = True
        except Exception:
            logger.exception("Email alert failed for job %s", job.pk)
            outcome["email"] = False

    if job.alert_webhook_url:
        try:
            check_target(job.alert_webhook_url)
            resp = requests.post(
                job.alert_webhook_url,
                json=build_payload(event, job, execution),
                timeout=10,
                headers={"User-Agent": settings.CRON_SERVICE["USER_AGENT"]},
            )
            resp.raise_for_status()
            outcome["webhook"] = True
        except (requests.RequestException, BlockedTargetError):
            logger.exception("Webhook alert failed for job %s", job.pk)
            outcome["webhook"] = False

    logger.info("Alert %s for job %s: %s", event, job.pk, outcome or "no channels configured")
    return outcome
