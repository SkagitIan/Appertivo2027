from django.conf import settings
from django.contrib.auth import login
from django.contrib.auth.views import LoginView
from django.shortcuts import redirect, render

from .forms import LoginForm, SignupForm


def home(request):
    return render(request, "home.html")


def about(request):
    return render(request, "site/about.html")


def privacy(request):
    return render(request, "site/privacy.html", {"contact_email": settings.CONTACT_EMAIL})


def terms(request):
    return render(request, "site/terms.html", {"contact_email": settings.CONTACT_EMAIL})


class AppLoginView(LoginView):
    template_name = "auth/login.html"
    authentication_form = LoginForm
    redirect_authenticated_user = True


SIGNUP_TOOL_KEYS = {"competitive", "pricewatcher", "menu", "full_toolkit"}


def signup(request):
    if request.user.is_authenticated:
        return redirect("app-overview")
    tool = request.GET.get("tool", "")
    if tool in SIGNUP_TOOL_KEYS:  # remembered so the tool picker can pre-check it after onboarding
        request.session["interest_tool"] = tool
    form = SignupForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        return redirect("onboarding")
    return render(request, "auth/signup.html", {"form": form})
