from uuid import uuid4

from django.contrib.auth import login
from django.db import transaction
from django.shortcuts import redirect, render
from django.utils.text import slugify
from django.views.decorators.http import require_http_methods

from apps.restaurants.models import Restaurant

from .forms import SignupForm
from .models import Organization, OrganizationMembership


def home(request):
    return render(request, "home.html")


@require_http_methods(["GET", "POST"])
def signup(request):
    if request.user.is_authenticated:
        return redirect("product-workspace")
    form = SignupForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            user = form.save()
            name = form.cleaned_data["restaurant_name"]
            organization = Organization.objects.create(
                name=name, slug=f"{slugify(name)[:17]}-{uuid4().hex}", created_by=user
            )
            OrganizationMembership.objects.create(
                organization=organization, user=user, role=OrganizationMembership.Role.OWNER
            )
            Restaurant.objects.create(organization=organization, name=name, created_by=user)
        login(request, user)
        return redirect("product-workspace")
    return render(request, "product/login.html", {"form": form, "signup": True})
