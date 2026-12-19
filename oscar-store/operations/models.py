"""Operations & Human-in-the-Loop (HITL) escalation models."""

from django.db import models


class PurchaseOrderDraft(models.Model):
    STATUS_PENDING = "Pending Approval"
    STATUS_APPROVED = "Approved & Sent"
    STATUS_REJECTED = "Rejected"

    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending Approval"),
        (STATUS_APPROVED, "Approved & Sent"),
        (STATUS_REJECTED, "Rejected"),
    ]

    po_number = models.CharField(max_length=40, unique=True, db_index=True)
    warehouse_partner = models.ForeignKey(
        "partner.Partner",
        on_delete=models.CASCADE,
        related_name="purchase_order_drafts",
    )
    product = models.ForeignKey(
        "catalogue.Product",
        on_delete=models.CASCADE,
        related_name="purchase_order_drafts",
    )
    current_stock = models.PositiveIntegerField(default=0)
    recommended_reorder_qty = models.PositiveIntegerField(default=25)
    drafted_supplier_email = models.TextField()
    status = models.CharField(
        max_length=32, choices=STATUS_CHOICES, default=STATUS_PENDING
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "po_number"]
        verbose_name = "Purchase Order Draft"
        verbose_name_plural = "Purchase Order Drafts"

    def __str__(self) -> str:
        return f"{self.po_number} — {self.warehouse_partner.name} / {self.product.title} ({self.status})"


class EscalationTicket(models.Model):
    REASON_HIGH_VALUE = "High-Value Refund/Credit"
    REASON_SENTIMENT = "Negative Customer Sentiment"
    REASON_POLICY = "Policy Exception"

    REASON_CHOICES = [
        (REASON_HIGH_VALUE, "High-Value Refund/Credit"),
        (REASON_SENTIMENT, "Negative Customer Sentiment"),
        (REASON_POLICY, "Policy Exception"),
    ]

    STATUS_OPEN = "Open - Needs Manager"
    STATUS_RESOLVED = "Resolved"

    STATUS_CHOICES = [
        (STATUS_OPEN, "Open - Needs Manager"),
        (STATUS_RESOLVED, "Resolved"),
    ]

    ticket_id = models.CharField(max_length=32, unique=True, db_index=True)
    order_number = models.CharField(max_length=64, null=True, blank=True)
    customer_message = models.TextField()
    escalation_reason = models.CharField(
        max_length=64, choices=REASON_CHOICES, default=REASON_POLICY
    )
    proposed_action = models.TextField()
    status = models.CharField(
        max_length=32, choices=STATUS_CHOICES, default=STATUS_OPEN
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Escalation Ticket"
        verbose_name_plural = "Escalation Tickets"

    def __str__(self) -> str:
        return f"{self.ticket_id} — {self.escalation_reason} ({self.status})"
