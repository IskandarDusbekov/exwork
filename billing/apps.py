# i18n: ok-file — admin / тизим текшируви
from django.apps import AppConfig


class BillingConfig(AppConfig):
    name = "billing"
    verbose_name = "Тўлов ва тарифлар"

    def ready(self):
        from django.db.models.signals import pre_delete

        from jobs.models import Job

        from . import lock
        pre_delete.connect(lock.on_job_delete, sender=Job, dispatch_uid="billing_seen_on_delete")
