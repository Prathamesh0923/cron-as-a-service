import json
from datetime import timedelta
from unittest import mock

import requests
from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone

from jobs import services, tasks
from jobs.models import Execution
from jobs.runner import perform_request

from .helpers import ALLOW_PRIVATE, fake_response, make_job, make_user

REQUEST = "jobs.runner.requests.request"
POST = "jobs.alerts.requests.post"


@override_settings(CRON_SERVICE=ALLOW_PRIVATE)
class RunJobTaskTests(TestCase):
    def setUp(self):
        self.user = make_user()

    def test_success_is_recorded(self):
        job = make_job(self.user, method="POST", body='{"a":1}', headers={"X-Token": "t"})
        with mock.patch(REQUEST, return_value=fake_response(201, "created")) as req:
            tasks.run_job.delay(job.pk)
        kwargs = req.call_args.kwargs
        self.assertEqual(req.call_args.args, ("POST", "https://example.com/hook"))
        self.assertEqual(kwargs["headers"]["X-Token"], "t")
        self.assertEqual(kwargs["data"], b'{"a":1}')
        self.assertEqual(kwargs["timeout"], 30)

        execution = Execution.objects.get()
        self.assertEqual((execution.status, execution.status_code, execution.attempt), ("success", 201, 1))
        self.assertEqual(execution.response_body, "created")
        job.refresh_from_db()
        self.assertEqual(job.last_status, "success")
        self.assertIsNotNone(job.last_run_at)

    def test_failure_retries_until_exhausted_then_alerts(self):
        job = make_job(self.user, max_retries=2, alert_email="ops@example.com")
        with mock.patch(REQUEST, return_value=fake_response(500, "boom")) as req:
            tasks.run_job.delay(job.pk)
        self.assertEqual(req.call_count, 3)

        executions = list(Execution.objects.order_by("attempt"))
        self.assertEqual([e.attempt for e in executions], [1, 2, 3])
        self.assertEqual([e.will_retry for e in executions], [True, True, False])
        self.assertEqual(len({e.run_id for e in executions}), 1)
        self.assertIn("Unexpected status 500", executions[-1].error)

        job.refresh_from_db()
        self.assertEqual(job.consecutive_failures, 1)
        self.assertTrue(job.is_alerting)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("is failing", mail.outbox[0].subject)

    def test_retry_then_success_does_not_alert(self):
        job = make_job(self.user, max_retries=3, alert_email="ops@example.com")
        responses = [requests.ConnectionError("refused"), fake_response(503), fake_response(200)]
        with mock.patch(REQUEST, side_effect=responses):
            tasks.run_job.delay(job.pk)
        self.assertEqual(list(Execution.objects.order_by("attempt").values_list("status", flat=True)),
                         ["failed", "failed", "success"])
        self.assertIn("ConnectionError", Execution.objects.get(attempt=1).error)
        job.refresh_from_db()
        self.assertEqual(job.consecutive_failures, 0)
        self.assertEqual(len(mail.outbox), 0)

    def test_retry_backoff_is_exponential(self):
        job = make_job(self.user, max_retries=3, retry_backoff_seconds=10)
        with mock.patch(REQUEST, return_value=fake_response(500)), \
                mock.patch.object(tasks.run_job, "apply_async") as apply_async:
            tasks.run_job(job.pk)
        self.assertEqual(apply_async.call_args.kwargs["countdown"], 10)
        self.assertEqual(apply_async.call_args.kwargs["kwargs"]["attempt"], 2)
        self.assertEqual([job.retry_delay(n) for n in (1, 2, 3)], [10, 20, 40])

    def test_alert_threshold_alert_once_and_recovery(self):
        job = make_job(self.user, alert_after_failures=2, alert_webhook_url="https://hooks.example.com/x")
        with mock.patch(REQUEST, return_value=fake_response(500)), mock.patch(POST) as post:
            tasks.run_job.delay(job.pk)
            self.assertEqual(post.call_count, 0)  # 1 failure < threshold 2
            tasks.run_job.delay(job.pk)
            self.assertEqual(post.call_count, 1)
            tasks.run_job.delay(job.pk)
            self.assertEqual(post.call_count, 1)  # already alerting: no spam

        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["event"], "job.failed")
        self.assertEqual(payload["job"]["consecutive_failures"], 2)
        json.dumps(payload)  # must be serialisable

        with mock.patch(REQUEST, return_value=fake_response(200)), mock.patch(POST) as post:
            tasks.run_job.delay(job.pk)
        self.assertEqual(post.call_args.kwargs["json"]["event"], "job.recovered")
        job.refresh_from_db()
        self.assertFalse(job.is_alerting)
        self.assertEqual(job.consecutive_failures, 0)

    def test_paused_job_skips_scheduled_but_runs_manual(self):
        job = make_job(self.user, enabled=False)
        with mock.patch(REQUEST, return_value=fake_response(200)) as req:
            tasks.run_job.delay(job.pk)
            self.assertEqual(req.call_count, 0)
            tasks.run_job.delay(job.pk, trigger="manual")
            self.assertEqual(req.call_count, 1)
        self.assertEqual(Execution.objects.get().trigger, "manual")

    def test_deleted_job_is_ignored(self):
        self.assertIsNone(tasks.run_job(999999))

    def test_timeout_and_body_truncation(self):
        job = make_job(self.user, timeout_seconds=5)
        with mock.patch(REQUEST, side_effect=requests.Timeout()):
            result = perform_request(job)
        self.assertFalse(result.success)
        self.assertEqual(result.error, "Timed out after 5s")

        with override_settings(CRON_SERVICE={**ALLOW_PRIVATE, "MAX_RESPONSE_BODY": 4}), \
                mock.patch(REQUEST, return_value=fake_response(200, "abcdefgh")):
            self.assertEqual(perform_request(job).response_body, "abcd")

    def test_prune_executions(self):
        job = make_job(self.user)
        now = timezone.now()
        for age in (1, 40):
            Execution.objects.create(job=job, status="success", started_at=now - timedelta(days=age),
                                     finished_at=now - timedelta(days=age))
        self.assertEqual(services.prune_executions(30), 1)
        self.assertEqual(Execution.objects.count(), 1)


@override_settings(CRON_SERVICE={**ALLOW_PRIVATE, "ALLOW_PRIVATE_TARGETS": False})
class SsrfGuardTests(TestCase):
    def test_private_targets_blocked(self):
        user = make_user()
        for url in ["http://127.0.0.1:8000/", "http://10.0.0.5/", "http://169.254.169.254/latest/meta-data"]:
            job = make_job(user, url=url)
            with self.subTest(url=url), mock.patch(REQUEST) as req:
                result = perform_request(job)
                self.assertFalse(result.success)
                self.assertTrue(result.error.startswith("Blocked"))
                req.assert_not_called()

    def test_public_ip_allowed(self):
        job = make_job(make_user(), url="http://93.184.215.14/")
        with mock.patch(REQUEST, return_value=fake_response(200)) as req:
            self.assertTrue(perform_request(job).success)
        req.assert_called_once()
