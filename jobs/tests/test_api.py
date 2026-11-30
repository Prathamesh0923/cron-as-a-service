import json
from unittest import mock

from django.test import override_settings
from django_celery_beat.models import PeriodicTask
from rest_framework.test import APITestCase

from jobs.models import Execution, Job

from .helpers import ALLOW_PRIVATE, fake_response, make_job, make_user

VALID_JOB = {
    "name": "Nightly report",
    "url": "https://example.com/report",
    "method": "POST",
    "headers": {"Authorization": "Bearer placeholder"},
    "cron_expression": "30  2 * * 1-5",
    "timezone": "Europe/Berlin",
    "max_retries": 2,
    "alert_email": "ops@example.com",
}


@override_settings(CRON_SERVICE=ALLOW_PRIVATE)
class JobApiTests(APITestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_authenticate(self.user)

    def test_requires_auth(self):
        self.client.force_authenticate(None)
        self.assertIn(self.client.get("/api/jobs/").status_code, (401, 403))

    def test_create_job_registers_beat_schedule(self):
        resp = self.client.post("/api/jobs/", VALID_JOB, format="json")
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data["cron_expression"], "30 2 * * 1-5")
        self.assertIsNotNone(resp.data["next_run_at"])

        job = Job.objects.get(pk=resp.data["id"])
        self.assertEqual(job.owner, self.user)
        task = PeriodicTask.objects.get(pk=job.periodic_task_id)
        self.assertEqual(task.task, "jobs.tasks.run_job")
        self.assertEqual(json.loads(task.args), [job.pk])
        self.assertTrue(task.enabled)
        c = task.crontab
        self.assertEqual((c.minute, c.hour, c.day_of_month, c.month_of_year, c.day_of_week),
                         ("30", "2", "*", "*", "1-5"))
        self.assertEqual(str(c.timezone), "Europe/Berlin")

    def test_validation_errors(self):
        cases = {
            "cron_expression": {"cron_expression": "every minute"},
            "timezone": {"timezone": "Nowhere/Land"},
            "expected_status_codes": {"expected_status_codes": "7xx"},
            "url": {"url": "ftp://example.com/file"},
        }
        for field, override in cases.items():
            with self.subTest(field=field):
                resp = self.client.post("/api/jobs/", {**VALID_JOB, **override}, format="json")
                self.assertEqual(resp.status_code, 400)
                self.assertIn(field, resp.data)

    def test_update_schedule_and_pause_resume(self):
        job_id = self.client.post("/api/jobs/", VALID_JOB, format="json").data["id"]
        resp = self.client.patch(f"/api/jobs/{job_id}/", {"cron_expression": "@hourly"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        task = PeriodicTask.objects.get(name=f"cron-job-{job_id}")
        self.assertEqual((task.crontab.minute, task.crontab.hour), ("0", "*"))

        self.assertFalse(self.client.post(f"/api/jobs/{job_id}/pause/").data["enabled"])
        task.refresh_from_db()
        self.assertFalse(task.enabled)
        self.assertTrue(self.client.post(f"/api/jobs/{job_id}/resume/").data["enabled"])
        task.refresh_from_db()
        self.assertTrue(task.enabled)

    def test_delete_removes_beat_schedule(self):
        job_id = self.client.post("/api/jobs/", VALID_JOB, format="json").data["id"]
        self.assertEqual(self.client.delete(f"/api/jobs/{job_id}/").status_code, 204)
        self.assertFalse(PeriodicTask.objects.filter(name=f"cron-job-{job_id}").exists())

    def test_users_only_see_their_own_jobs(self):
        other_job = make_job(make_user("bob"))
        self.assertEqual(self.client.get(f"/api/jobs/{other_job.pk}/").status_code, 404)
        self.assertEqual(self.client.get("/api/jobs/").data["count"], 0)
        self.assertEqual(self.client.post(f"/api/jobs/{other_job.pk}/run/").status_code, 404)

    def test_run_now_executes_and_history_is_listed(self):
        job = make_job(self.user)
        with mock.patch("jobs.runner.requests.request", return_value=fake_response(200, "hi")):
            resp = self.client.post(f"/api/jobs/{job.pk}/run/")
        self.assertEqual(resp.status_code, 202)

        history = self.client.get(f"/api/jobs/{job.pk}/executions/").data
        self.assertEqual(history["count"], 1)
        self.assertEqual(history["results"][0]["trigger"], "manual")
        self.assertEqual(history["results"][0]["run_id"], resp.data["run_id"])

        self.assertEqual(self.client.get("/api/executions/?status=failed").data["count"], 0)
        self.assertEqual(self.client.get(f"/api/executions/?job={job.pk}&status=success").data["count"], 1)

        stats = self.client.get(f"/api/jobs/{job.pk}/stats/").data
        self.assertEqual((stats["runs"], stats["succeeded"], stats["success_rate"]), (1, 1, 100.0))

    def test_execution_history_hidden_from_other_users(self):
        job = make_job(make_user("bob"))
        from django.utils import timezone
        ex = Execution.objects.create(job=job, status="success", started_at=timezone.now(), finished_at=timezone.now())
        self.assertEqual(self.client.get(f"/api/executions/{ex.pk}/").status_code, 404)

    def test_cron_preview(self):
        resp = self.client.get("/api/cron/preview/", {"expression": "*/10 * * * *", "count": 3})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data["next_runs"]), 3)
        self.assertEqual(self.client.get("/api/cron/preview/", {"expression": "nope"}).status_code, 400)
