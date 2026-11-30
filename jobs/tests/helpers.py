from unittest import mock

import requests
from django.conf import settings
from django.contrib.auth import get_user_model

from jobs.models import Job

ALLOW_PRIVATE = {**settings.CRON_SERVICE, "ALLOW_PRIVATE_TARGETS": True}


def make_user(username="alice"):
    return get_user_model().objects.create_user(username=username, password="test-pass-123")


def make_job(owner, **overrides):
    data = {
        "owner": owner,
        "name": "Ping",
        "url": "https://example.com/hook",
        "cron_expression": "*/5 * * * *",
        "max_retries": 0,
        "retry_backoff_seconds": 1,
    }
    data.update(overrides)
    return Job.objects.create(**data)


def fake_response(status_code=200, text="ok"):
    resp = mock.Mock(spec=requests.Response)
    resp.status_code = status_code
    resp.text = text
    return resp
