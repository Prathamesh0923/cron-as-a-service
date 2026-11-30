from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from .models import Job
from .scheduling import remove_periodic_task, sync_periodic_task


@receiver(post_save, sender=Job)
def job_saved(sender, instance, update_fields=None, raw=False, **kwargs):
    if raw:
        return
    if update_fields and set(update_fields) <= Job.RUNTIME_FIELDS:
        return
    sync_periodic_task(instance)


@receiver(post_delete, sender=Job)
def job_deleted(sender, instance, **kwargs):
    remove_periodic_task(instance)
