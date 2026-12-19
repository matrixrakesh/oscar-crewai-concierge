"""URL configuration for the Oscar Autonomous Commerce Crew sandbox."""

from django.apps import apps
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

from oscar_store.compat import apply_oscar_accounts_patch
from oscar_store.concierge_views import concierge_chat, run_stock_audit_view

apply_oscar_accounts_patch()

urlpatterns = [
    path("i18n/", include("django.conf.urls.i18n")),
    path("admin/", admin.site.urls),
    path("api/", include("oscarapi.urls")),
    path("dashboard/accounts/", apps.get_app_config("accounts_dashboard").urls),
    path("concierge/chat/", concierge_chat, name="concierge-chat"),
    path("concierge/run-stock-audit/", run_stock_audit_view, name="concierge-stock-audit"),
    path("", include(apps.get_app_config("oscar").urls[0])),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
