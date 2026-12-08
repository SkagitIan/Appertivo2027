"""Mock checkout. Nothing is charged and no payment details are collected.

`start_checkout` is the single seam to replace when Stripe is connected: create a Stripe Checkout
Session for the chosen tools here, return its URL, and let Stripe's webhook (not this function)
confirm payment. Card data must never touch this server.
"""
from dataclasses import dataclass, field
from decimal import Decimal

from .tool_catalog import monthly_total


@dataclass
class CheckoutResult:
    mode: str
    charged: bool
    monthly_total: Decimal
    tool_keys: list = field(default_factory=list)
    message: str = ""


def start_checkout(organization, paid_tool_keys):
    keys = list(paid_tool_keys)
    total = monthly_total(keys)
    if keys:
        message = "Your selections are saved. Billing isn't live yet, so nothing was charged."
    else:
        message = "You're all set with the free tools."
    return CheckoutResult(mode="mock", charged=False, monthly_total=total, tool_keys=keys, message=message)
