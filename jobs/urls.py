from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import CronPreviewView, ExecutionViewSet, JobViewSet

router = DefaultRouter()
router.register("jobs", JobViewSet, basename="job")
router.register("executions", ExecutionViewSet, basename="execution")

urlpatterns = [
    path("cron/preview/", CronPreviewView.as_view(), name="cron-preview"),
    path("", include(router.urls)),
]
