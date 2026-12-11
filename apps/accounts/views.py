import json

from django.conf import settings
from django.contrib.auth import login
from django.contrib.auth.views import LoginView
from django.shortcuts import redirect, render

from django.contrib import messages

from .emails import send_templated_email, send_welcome_email
from .ratelimit import rate_limit
from .forms import ContactForm, LoginForm, SignupForm
from .models import ContactMessage


HOME_FAQ = [
    ("What is restaurant competitive analysis?", "Restaurant competitive analysis is the process of comparing your restaurant with nearby competitors on menus, prices, positioning, reviews, and guest appeal. Appertivo turns that research into a practical report."),
    ("How can I track vendor price changes?", "PriceWatcher is designed to let restaurant owners upload invoices, compare line items over time, and identify price changes or discrepancies that deserve attention."),
    ("What does menu analysis help with?", "Menu analysis helps identify pricing patterns, underperforming categories, item gaps, and opportunities to make your menu easier to understand and more profitable."),
]


def home(request):
    site = settings.SITE_URL
    graph = [
        {"@type": "Organization", "@id": f"{site}/#org", "name": "Appertivo", "url": site + "/",
         "logo": f"{site}/static/site/icons/icon-512.png"},
        {"@type": "WebSite", "@id": f"{site}/#website", "url": site + "/", "name": "Appertivo", "publisher": {"@id": f"{site}/#org"}},
        {"@type": "FAQPage", "mainEntity": [
            {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in HOME_FAQ]},
    ]
    # `<` is escaped so the JSON cannot close the script tag.
    jsonld = json.dumps({"@context": "https://schema.org", "@graph": graph}).replace("<", "\\u003c")
    return render(request, "home.html", {"jsonld": jsonld})


def about(request):
    return render(request, "site/about.html")


@rate_limit("contact", 5, 3600)
def _contact_post(request):
    form = ContactForm(request.POST)
    if form.is_valid() and not form.cleaned_data["website"]:
        data = form.cleaned_data
        note = ContactMessage.objects.create(name=data["name"], email=data["email"], topic=data["topic"], message=data["message"],
                                             user=request.user if request.user.is_authenticated else None)
        if settings.CONTACT_EMAIL:
            note.emailed = send_templated_email(
                settings.CONTACT_EMAIL, f"Appertivo contact: {note.get_topic_display()}", "contact_message",
                {"note": note, "admin_url": f"{settings.SITE_URL}/admin/accounts/contactmessage/{note.pk}/change/"}, headers={"Reply-To": note.email})
            note.save(update_fields=["emailed"])
        messages.success(request, "Thanks. We got your message and will reply by email.")
        return redirect("contact")
    return form


def contact(request):
    form = None
    if request.method == "POST":
        result = _contact_post(request)
        if not isinstance(result, ContactForm):
            return result  # redirect, or the 429 from the rate limit
        form = result
    if form is None:
        initial = {"email": request.user.email, "name": (request.user.display_name or "")} if request.user.is_authenticated else {}
        form = ContactForm(initial={**initial, "topic": request.GET.get("topic", "question")})
    return render(request, "site/contact.html", {"contact_email": settings.CONTACT_EMAIL, "form": form})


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
        send_welcome_email(user)
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        return redirect("onboarding")
    return render(request, "auth/signup.html", {"form": form})


def password_reset_sent(request):
    return render(request, "auth/password_reset_sent.html")


def password_reset_done(request):
    return render(request, "auth/password_reset_done.html")
