"""Compatibility patch for django-oscar-accounts 3.0.1 on Django 6.1+.

Account._balance() aggregates self.transactions before Account has a primary key
on first insert, which raises ValueError on newer Django versions.
"""

from decimal import Decimal


def apply_oscar_accounts_patch() -> None:
    from oscar_accounts.models import Account

    orig_balance = Account._balance
    if getattr(orig_balance, "_django6_patched", False):
        return

    def safe_balance(self):
        if not self.pk:
            return Decimal("0.00")
        return orig_balance(self)

    safe_balance._django6_patched = True  # type: ignore[attr-defined]
    Account._balance = safe_balance
