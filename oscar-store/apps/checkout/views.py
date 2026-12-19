"""Custom Oscar checkout views with a working Sandbox Payment Gateway & Store Credit."""

from __future__ import annotations

import uuid

from django.contrib import messages
from oscar.apps.checkout import exceptions as checkout_exceptions
from oscar.apps.checkout.views import PaymentDetailsView as CorePaymentDetailsView
from oscar.apps.order.models import Order
from oscar.apps.payment.models import Source, SourceType
from oscar_accounts import core as accounts_core
from oscar_accounts import exceptions as account_exceptions
from oscar_accounts import facade as accounts_facade
from oscar_accounts.models import Account

SESSION_METHOD_KEY = "sandbox_payment_method"
SESSION_CREDIT_CODE_KEY = "sandbox_store_credit_code"
SESSION_CARD_LAST4_KEY = "sandbox_card_last4"

METHOD_SANDBOX_CARD = "sandbox_card"
METHOD_STORE_CREDIT = "store_credit"


class PaymentDetailsView(CorePaymentDetailsView):
    """Handles Sandbox Test Card / UPI (instant approval) and Store Credit payments."""

    def generate_order_number(self, basket):
        """Generate a unique order number avoiding collisions with seeded orders."""
        candidate = 100000 + (basket.id or 1)
        numeric_numbers = [
            int(n) for n in Order.objects.values_list("number", flat=True) if str(n).isdigit()
        ]
        if numeric_numbers:
            candidate = max(candidate, max(numeric_numbers) + 1)
        while Order.objects.filter(number=str(candidate)).exists():
            candidate += 1
        return str(candidate)

    def _get_user_store_credit_accounts(self) -> list[Account]:
        user = self.request.user
        if not user.is_authenticated:
            return []
        return list(
            Account.objects.filter(primary_user=user, status=Account.OPEN).order_by("-balance")
        )

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        selected_method = kwargs.get("payment_method") or self.request.session.get(
            SESSION_METHOD_KEY, METHOD_SANDBOX_CARD
        )
        credit_code = kwargs.get("store_credit_code") or self.request.session.get(
            SESSION_CREDIT_CODE_KEY, ""
        )
        card_last4 = kwargs.get("card_last4") or self.request.session.get(
            SESSION_CARD_LAST4_KEY, "4242"
        )
        ctx.update(
            {
                "selected_payment_method": selected_method,
                "store_credit_code": credit_code,
                "card_last4": card_last4,
                "user_credit_accounts": self._get_user_store_credit_accounts(),
            }
        )
        return ctx

    def handle_payment_details_submission(self, request):
        method = request.POST.get("payment_method", METHOD_SANDBOX_CARD).strip()
        card_number = "".join(ch for ch in request.POST.get("card_number", "4242424242424242") if ch.isdigit())
        card_last4 = card_number[-4:] if len(card_number) >= 4 else "4242"
        upi_id = request.POST.get("upi_id", "").strip()
        store_credit_code = request.POST.get("store_credit_code", "").strip().upper()

        if method == METHOD_STORE_CREDIT:
            if not store_credit_code:
                messages.error(request, "Please enter a Store Credit account code (e.g. SC-XXXXXXXXXX).")
                return self.render_payment_details(
                    request, payment_method=method, store_credit_code=store_credit_code
                )
            acct = Account.objects.filter(code__iexact=store_credit_code, status=Account.OPEN).first()
            if acct is None:
                messages.error(request, f"Store Credit account '{store_credit_code}' was not found or is closed.")
                return self.render_payment_details(
                    request, payment_method=method, store_credit_code=store_credit_code
                )
            store_credit_code = acct.code

        request.session[SESSION_METHOD_KEY] = method
        request.session[SESSION_CREDIT_CODE_KEY] = store_credit_code
        request.session[SESSION_CARD_LAST4_KEY] = upi_id or card_last4

        return self.render_preview(
            request,
            payment_method=method,
            store_credit_code=store_credit_code,
            card_last4=upi_id or card_last4,
        )

    def handle_place_order_submission(self, request):
        method = request.POST.get("payment_method") or request.session.get(
            SESSION_METHOD_KEY, METHOD_SANDBOX_CARD
        )
        store_credit_code = request.POST.get("store_credit_code") or request.session.get(
            SESSION_CREDIT_CODE_KEY, ""
        )
        card_last4 = request.POST.get("card_last4") or request.session.get(
            SESSION_CARD_LAST4_KEY, "4242"
        )
        return self.submit(
            **self.build_submission(
                payment_kwargs={
                    "payment_method": method,
                    "store_credit_code": store_credit_code,
                    "card_last4": card_last4,
                }
            )
        )

    def handle_payment(self, order_number, total, **kwargs):
        method = kwargs.get("payment_method", METHOD_SANDBOX_CARD)
        store_credit_code = kwargs.get("store_credit_code", "").strip()
        card_last4 = kwargs.get("card_last4", "4242")

        if method == METHOD_STORE_CREDIT and store_credit_code:
            account = Account.objects.filter(
                code__iexact=store_credit_code, status=Account.OPEN
            ).first()
            if account is None:
                raise checkout_exceptions.UnableToTakePayment(
                    f"Store Credit account '{store_credit_code}' is invalid or closed."
                )
            if account.balance < total.incl_tax:
                raise checkout_exceptions.UnableToTakePayment(
                    f"Insufficient Store Credit balance ({account.balance} {total.currency}) "
                    f"for order total ({total.incl_tax} {total.currency})."
                )
            try:
                destination = accounts_core.redemptions_account()
                transfer = accounts_facade.transfer(
                    source=account,
                    destination=destination,
                    amount=total.incl_tax,
                    user=self.request.user if self.request.user.is_authenticated else None,
                    merchant_reference=str(order_number),
                    description=f"Payment for order #{order_number}",
                )
            except account_exceptions.AccountException as exc:
                raise checkout_exceptions.UnableToTakePayment(str(exc)) from exc

            source_type, _ = SourceType.objects.get_or_create(name="Store Credit")
            source = Source(
                source_type=source_type,
                currency=total.currency,
                amount_allocated=total.incl_tax,
                amount_debited=total.incl_tax,
                reference=transfer.reference,
                label=f"Store Credit ({account.code})",
            )
            self.add_payment_source(source)
            self.add_payment_event("Settled", total.incl_tax, reference=transfer.reference)
            return

        # Default: Sandbox Test Card / UPI (Instant Approval)
        reference = f"SBX-{uuid.uuid4().hex[:12].upper()}"
        source_type, _ = SourceType.objects.get_or_create(name="Sandbox Gateway")
        source = Source(
            source_type=source_type,
            currency=total.currency,
            amount_allocated=total.incl_tax,
            amount_debited=total.incl_tax,
            reference=reference,
            label=f"Sandbox Test ({card_last4})",
        )
        self.add_payment_source(source)
        self.add_payment_event("Settled", total.incl_tax, reference=reference)
