"""Shipment & Shiprocket-compatible AWB tracking model."""

from django.db import models


class ShipmentTracking(models.Model):
    STATUS_MANIFESTED = "Manifested"
    STATUS_IN_TRANSIT = "In Transit"
    STATUS_OUT_FOR_DELIVERY = "Out for Delivery"
    STATUS_DELIVERED = "Delivered"
    STATUS_RETURN_SCHEDULED = "Return Pickup Scheduled"

    STATUS_CHOICES = [
        (STATUS_MANIFESTED, "Manifested"),
        (STATUS_IN_TRANSIT, "In Transit"),
        (STATUS_OUT_FOR_DELIVERY, "Out for Delivery"),
        (STATUS_DELIVERED, "Delivered"),
        (STATUS_RETURN_SCHEDULED, "Return Pickup Scheduled"),
    ]

    order = models.OneToOneField(
        "order.Order",
        on_delete=models.CASCADE,
        related_name="shipment",
    )
    awb_number = models.CharField(max_length=64, unique=True, db_index=True)
    courier_partner = models.CharField(max_length=100)
    origin_hub = models.ForeignKey(
        "partner.Partner",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="origin_shipments",
    )
    current_status = models.CharField(
        max_length=40, choices=STATUS_CHOICES, default=STATUS_MANIFESTED
    )
    tracking_history = models.JSONField(default=list, blank=True)
    reverse_awb_number = models.CharField(
        max_length=64, null=True, blank=True, db_index=True
    )
    reverse_reason = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Shipment Tracking"
        verbose_name_plural = "Shipment Tracking Records"

    def __str__(self) -> str:
        return f"Order #{self.order.number} — {self.awb_number} ({self.current_status})"
