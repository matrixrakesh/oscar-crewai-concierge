"""Signals to auto-assign courier AWB tracking on new Oscar orders."""

from django.db.models.signals import post_save
from django.dispatch import receiver
from oscar.apps.order.models import Order

from logistics.services import assign_shipment_for_order


@receiver(post_save, sender=Order, dispatch_uid="logistics_assign_awb_on_order_create")
def auto_assign_awb(sender, instance: Order, created: bool, **kwargs) -> None:
    if created:
        assign_shipment_for_order(instance)
