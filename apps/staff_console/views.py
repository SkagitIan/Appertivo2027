"""Staff console: customers and what to do about them. Views parse and check access; logic is in customers.py and
apps.workspace.staff_tools.perform (caps and previews live there)."""
from django.contrib import messages
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.forms import ResetRequestForm
from apps.restaurants.models import Restaurant
from apps.workspace import staff_tools
from apps.workspace.services import can_preview_prospects, preview_restaurant_for_user
from . import customers, funnel
from .access import staff_only


@staff_only
def home(request):
    return render(request, "staff/home.html", {"rows": customers.list_rows(), "nav": "customers",
                                              "funnel": funnel.snapshot(request.GET.get("days"))})


@staff_only
def customer(request, pk):
    restaurant = get_object_or_404(Restaurant.objects.select_related("organization", "venue"), pk=pk)
    f = customers.facts(restaurant)
    return render(request, "staff/customer.html", {
        "restaurant": restaurant, "owners": customers.owners(restaurant), "f": f, "cards": customers.actions(restaurant, f),
        "feedback": customers.feedback_for(restaurant), "runs": restaurant.acquisition_runs.order_by("-id")[:6],
        "preview": request.session.pop("staff_preview", None), "preview_available": bool(preview_restaurant_for_user(request.user, restaurant.pk)),
        "customer_preview_available": can_preview_prospects(request.user), "nav": "customers"})


@staff_only
@require_POST
def do(request, pk, name):
    restaurant = get_object_or_404(Restaurant.objects.select_related("organization", "venue"), pk=pk)
    if name not in {c["key"] for c in customers.actions(restaurant, customers.facts(restaurant))}:
        raise Http404
    staff_tools.perform(request, restaurant, name)
    return redirect("staff-customer", pk=pk)


@staff_only
@require_POST
def send_reset(request, pk):
    """Customer service: email the owner a password reset link (the same email they get from the login page)."""
    restaurant = get_object_or_404(Restaurant, pk=pk)
    sent = 0
    for user in customers.owners(restaurant):
        form = ResetRequestForm({"email": user.email})
        if form.is_valid():
            form.save(request=request)
            sent += 1
    messages.success(request, f"Password reset email sent to {sent} account(s).") if sent else messages.error(request, "No account to email.")
    return redirect("staff-customer", pk=pk)
