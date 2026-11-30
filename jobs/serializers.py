from rest_framework import serializers

from . import cron, status_codes
from .models import Execution, Job


class JobSerializer(serializers.ModelSerializer):
    next_run_at = serializers.SerializerMethodField()

    class Meta:
        model = Job
        fields = [
            "id", "name", "description", "url", "method", "headers", "body", "timeout_seconds",
            "expected_status_codes", "cron_expression", "timezone", "enabled", "max_retries",
            "retry_backoff_seconds", "alert_email", "alert_webhook_url", "alert_after_failures",
            "consecutive_failures", "is_alerting", "last_run_at", "last_status", "next_run_at",
            "created_at", "updated_at",
        ]
        read_only_fields = [
            "consecutive_failures", "is_alerting", "last_run_at", "last_status", "created_at", "updated_at",
        ]

    def get_next_run_at(self, obj):
        return obj.next_run_at()

    def validate_url(self, value):
        if not value.lower().startswith(("http://", "https://")):
            raise serializers.ValidationError("Only http and https URLs are allowed.")
        return value

    def validate_headers(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError("Headers must be a JSON object.")
        for key, val in value.items():
            if not isinstance(val, (str, int, float)):
                raise serializers.ValidationError(f"Header {key!r} must be a string.")
        return {str(k): str(v) for k, v in value.items()}

    def validate_expected_status_codes(self, value):
        try:
            status_codes.parse_spec(value)
        except status_codes.StatusSpecError as exc:
            raise serializers.ValidationError(str(exc))
        return value.replace(" ", "")

    def validate_timezone(self, value):
        try:
            cron.get_zone(value)
        except cron.CronError as exc:
            raise serializers.ValidationError(str(exc))
        return value

    def validate(self, attrs):
        expression = attrs.get("cron_expression", getattr(self.instance, "cron_expression", None))
        tz_name = attrs.get("timezone", getattr(self.instance, "timezone", "UTC"))
        try:
            cron.validate(expression, tz_name)
        except cron.CronError as exc:
            raise serializers.ValidationError({"cron_expression": str(exc)})
        if "cron_expression" in attrs:
            attrs["cron_expression"] = " ".join(attrs["cron_expression"].split())
        return attrs


class ExecutionSerializer(serializers.ModelSerializer):
    job_name = serializers.CharField(source="job.name", read_only=True)

    class Meta:
        model = Execution
        fields = [
            "id", "job", "job_name", "run_id", "attempt", "trigger", "status", "will_retry", "status_code",
            "response_body", "error", "duration_ms", "started_at", "finished_at",
        ]
        read_only_fields = fields


class CronPreviewSerializer(serializers.Serializer):
    expression = serializers.CharField()
    timezone = serializers.CharField(default="UTC")
    count = serializers.IntegerField(default=5, min_value=1, max_value=50)
