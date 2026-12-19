from django.contrib import admin

from operations.models import EscalationTicket, PurchaseOrderDraft


@admin.register(PurchaseOrderDraft)
class PurchaseOrderDraftAdmin(admin.ModelAdmin):
    list_display = (
        "po_number",
        "warehouse_partner",
        "product",
        "current_stock",
        "recommended_reorder_qty",
        "status",
        "created_at",
    )
    list_filter = ("status", "warehouse_partner")
    search_fields = ("po_number", "product__title", "product__upc", "warehouse_partner__name")
    readonly_fields = ("created_at",)
    actions = ("approve_and_send_po", "reject_po")

    @admin.action(description="Approve & Send Purchase Order")
    def approve_and_send_po(self, request, queryset) -> None:
        updated = queryset.exclude(status=PurchaseOrderDraft.STATUS_APPROVED).update(
            status=PurchaseOrderDraft.STATUS_APPROVED
        )
        self.message_user(request, f"Approved & marked as sent: {updated} purchase order(s).")

    @admin.action(description="Reject Purchase Order")
    def reject_po(self, request, queryset) -> None:
        updated = queryset.exclude(status=PurchaseOrderDraft.STATUS_REJECTED).update(
            status=PurchaseOrderDraft.STATUS_REJECTED
        )
        self.message_user(request, f"Rejected {updated} purchase order(s).")


@admin.register(EscalationTicket)
class EscalationTicketAdmin(admin.ModelAdmin):
    list_display = (
        "ticket_id",
        "order_number",
        "escalation_reason",
        "status",
        "created_at",
    )
    list_filter = ("status", "escalation_reason")
    search_fields = ("ticket_id", "order_number", "customer_message", "proposed_action")
    readonly_fields = ("created_at",)
    actions = ("mark_resolved",)

    @admin.action(description="Mark Escalation Resolved")
    def mark_resolved(self, request, queryset) -> None:
        updated = queryset.exclude(status=EscalationTicket.STATUS_RESOLVED).update(
            status=EscalationTicket.STATUS_RESOLVED
        )
        self.message_user(request, f"Marked {updated} escalation ticket(s) as resolved.")
