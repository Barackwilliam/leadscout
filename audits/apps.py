from django.apps import AppConfig
from django.db.models.signals import post_migrate


class AuditsConfig(AppConfig):
    name = "audits"

    def ready(self):
        from .db_security import enable_rls_after_migrate

        # post_migrate fires once per app; a fixed dispatch_uid keeps a single
        # receiver, and the function only touches tables still without RLS.
        post_migrate.connect(enable_rls_after_migrate, dispatch_uid="audits.enable_rls")
