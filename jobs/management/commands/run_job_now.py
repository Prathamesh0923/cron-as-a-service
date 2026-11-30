import uuid

from django.core.management.base import BaseCommand, CommandError

from jobs import services
from jobs.models import Execution, Job


class Command(BaseCommand):
    help = "Run a job once, synchronously, in this process (no worker needed). Retries are not scheduled."

    def add_arguments(self, parser):
        parser.add_argument("job_id", type=int)

    def handle(self, *args, job_id, **options):
        job = Job.objects.filter(pk=job_id).first()
        if job is None:
            raise CommandError(f"Job {job_id} does not exist")
        execution = services.run_attempt(
            job, trigger=Execution.Trigger.MANUAL, run_id=uuid.uuid4(), attempt=1, allow_retry=False
        )
        self.stdout.write(
            f"{execution.status.upper()} status={execution.status_code} {execution.duration_ms}ms {execution.error}".rstrip()
        )
