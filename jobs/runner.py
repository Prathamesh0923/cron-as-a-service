"""Perform one HTTP attempt for a job and turn it into a result."""
import time
from dataclasses import dataclass

import requests
from django.conf import settings

from . import status_codes
from .netguard import BlockedTargetError, check_target


@dataclass
class AttemptResult:
    success: bool
    status_code: int | None
    response_body: str
    error: str
    duration_ms: int


def perform_request(job) -> AttemptResult:
    conf = settings.CRON_SERVICE
    headers = {"User-Agent": conf["USER_AGENT"], **{str(k): str(v) for k, v in (job.headers or {}).items()}}
    started = time.monotonic()

    def elapsed_ms() -> int:
        return int((time.monotonic() - started) * 1000)

    try:
        check_target(job.url)
        response = requests.request(
            job.method,
            job.url,
            headers=headers,
            data=job.body.encode("utf-8") if job.body else None,
            timeout=job.timeout_seconds,
            allow_redirects=False,
        )
    except BlockedTargetError as exc:
        return AttemptResult(False, None, "", f"Blocked: {exc}", elapsed_ms())
    except requests.Timeout:
        return AttemptResult(False, None, "", f"Timed out after {job.timeout_seconds}s", elapsed_ms())
    except requests.RequestException as exc:
        return AttemptResult(False, None, "", f"{type(exc).__name__}: {exc}", elapsed_ms())

    body = response.text[: conf["MAX_RESPONSE_BODY"]] if job.method != "HEAD" else ""
    ok = status_codes.matches(job.expected_status_codes, response.status_code)
    error = "" if ok else f"Unexpected status {response.status_code} (expected {job.expected_status_codes})"
    return AttemptResult(ok, response.status_code, body, error, elapsed_ms())
