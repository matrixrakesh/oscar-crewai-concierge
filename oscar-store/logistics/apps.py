from django.apps import AppConfig


class LogisticsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "logistics"
    verbose_name = "Logistics & AWB Tracking"

    def ready(self) -> None:
        from logistics import signals  # noqa: F401
