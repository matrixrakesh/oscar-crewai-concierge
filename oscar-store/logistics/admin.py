from django.contrib import admin

from logistics.models import ShipmentTracking


@admin.register(ShipmentTracking)
class ShipmentTrackingAdmin(admin.ModelAdmin):
    list_display = (
        "order_number",
        "awb_number",
        "courier_partner",
        "origin_hub",
        "current_status",
        "reverse_awb_number",
        "updated_at",
    )
    list_filter = ("current_status", "courier_partner", "origin_hub")
    search_fields = ("order__number", "awb_number", "reverse_awb_number", "courier_partner")
    readonly_fields = ("created_at", "updated_at")
    autocomplete_fields = ("order", "origin_hub")

    @admin.display(description="Order #", ordering="order__number")
    def order_number(self, obj: ShipmentTracking) -> str:
        return obj.order.number
