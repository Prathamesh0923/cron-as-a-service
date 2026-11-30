import uuid

from django import forms
from django.contrib import admin, messages

from . import cron, status_codes
from .models import Execution, Job
from .tasks import run_job


class JobAdminForm(forms.ModelForm):
    class Meta:
        model = Job
        fields = "__all__"

    def clean_expected_status_codes(self):
        value = self.cleaned_data["expected_status_codes"]
        try:
            status_codes.parse_spec(value)
        except status_codes.StatusSpecError as exc:
            raise forms.ValidationError(str(exc))
        return value

    def clean(self):
        data = super().clean()
        if data.get("cron_expression"):
            try:
                cron.validate(data["cron_expression"], data.get("timezone") or "UTC")
            except cron.CronError as exc:
                self.add_error("cron_expression", str(exc))
        return data


@admin.register(Job)
class JobAdmin(admin.ModelAdmin):
    form = JobAdminForm
    list_display = ("name", "method", "url", "cron_expression", "timezone", "enabled", "last_status",
                    "consecutive_failures", "is_alerting", "last_run_at")
    list_filter = ("enabled", "is_alerting", "method", "last_status")
    search_fields = ("name", "url")
    readonly_fields = ("consecutive_failures", "is_alerting", "last_run_at", "last_status", "periodic_task",
                       "created_at", "updated_at")
    actions = ("run_now",)

    @admin.action(description="Run selected jobs now")
    def run_now(self, request, queryset):
        for job in queryset:
            run_job.delay(job_id=job.pk, trigger=Execution.Trigger.MANUAL, run_id=str(uuid.uuid4()))
        self.message_user(request, f"Queued {queryset.count()} job(s).", messages.SUCCESS)


@admin.register(Execution)
class ExecutionAdmin(admin.ModelAdmin):
    list_display = ("job", "attempt", "trigger", "status", "status_code", "duration_ms", "will_retry", "started_at")
    list_filter = ("status", "trigger", "will_retry")
    search_fields = ("job__name", "run_id")
    readonly_fields = [f.name for f in Execution._meta.fields]

    def has_add_permission(self, request):
        return False
