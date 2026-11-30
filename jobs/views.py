import uuid

from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from . import cron, services
from .models import Execution, Job
from .serializers import CronPreviewSerializer, ExecutionSerializer, JobSerializer
from .tasks import run_job


def _filter_executions(queryset, params):
    if status_value := params.get("status"):
        queryset = queryset.filter(status=status_value)
    if trigger := params.get("trigger"):
        queryset = queryset.filter(trigger=trigger)
    if run_id := params.get("run_id"):
        try:
            queryset = queryset.filter(run_id=uuid.UUID(run_id))
        except ValueError:
            queryset = queryset.none()
    return queryset


class JobViewSet(viewsets.ModelViewSet):
    serializer_class = JobSerializer

    def get_queryset(self):
        qs = Job.objects.filter(owner=self.request.user)
        if (enabled := self.request.query_params.get("enabled")) in ("true", "false"):
            qs = qs.filter(enabled=enabled == "true")
        if self.request.query_params.get("alerting") == "true":
            qs = qs.filter(is_alerting=True)
        return qs

    def perform_create(self, serializer):
        serializer.save(owner=self.request.user)

    @action(detail=True, methods=["post"])
    def run(self, request, pk=None):
        """Trigger the job now (independent of its schedule; works on paused jobs too)."""
        job = self.get_object()
        run_id = str(uuid.uuid4())
        run_job.delay(job_id=job.pk, trigger=Execution.Trigger.MANUAL, run_id=run_id)
        return Response({"job": job.pk, "run_id": run_id, "status": "queued"}, status=status.HTTP_202_ACCEPTED)

    @action(detail=True, methods=["post"])
    def pause(self, request, pk=None):
        return self._set_enabled(False)

    @action(detail=True, methods=["post"])
    def resume(self, request, pk=None):
        return self._set_enabled(True)

    def _set_enabled(self, enabled: bool):
        job = self.get_object()
        job.enabled = enabled
        job.save(update_fields=["enabled", "updated_at"])
        return Response(self.get_serializer(job).data)

    @action(detail=True, methods=["get"])
    def executions(self, request, pk=None):
        job = self.get_object()
        qs = _filter_executions(job.executions.select_related("job"), request.query_params)
        page = self.paginate_queryset(qs)
        return self.get_paginated_response(ExecutionSerializer(page, many=True).data)

    @action(detail=True, methods=["get"])
    def stats(self, request, pk=None):
        return Response(services.job_stats(self.get_object()))


class ExecutionViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = ExecutionSerializer

    def get_queryset(self):
        qs = Execution.objects.filter(job__owner=self.request.user).select_related("job")
        if job_id := self.request.query_params.get("job"):
            qs = qs.filter(job_id=job_id) if job_id.isdigit() else qs.none()
        return _filter_executions(qs, self.request.query_params)


class CronPreviewView(APIView):
    """GET /api/cron/preview/?expression=*/15 * * * *&timezone=Europe/Berlin&count=5"""

    def get(self, request):
        params = CronPreviewSerializer(data=request.query_params)
        params.is_valid(raise_exception=True)
        data = params.validated_data
        try:
            runs = cron.next_runs(data["expression"], data["timezone"], count=data["count"])
        except cron.CronError as exc:
            return Response({"expression": [str(exc)]}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"expression": data["expression"], "timezone": data["timezone"], "next_runs": runs})
