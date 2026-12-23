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


def home(request):
    """The public home page. Appertivo is the company and the one product."""
    from apps.free_tools.views import HOME_FAQ
    from apps.workspace.subscription import plans

    site = settings.SITE_URL
    offers = plans()
    # Made-up dishes for the sample phone screen: name, your price, places, local price, position, difference, starred.
    example_menu = [("Ribeye", "$38.00", 5, "$44.00", "below", "-$6.00", True), ("Fish & Chips", "$19.00", 4, "$16.00", "above", "+$3.00", False),
                    ("Chicken Marsala", "$27.00", 3, "$31.00", "below", "-$4.00", False), ("Cheeseburger", "$17.00", 6, "$17.00", "in_line", "$0.00", False)]
    on_sale = any(plan["available"] for plan in offers)
    faq = [(q, a if on_sale or q != "What does it cost?" else
            "Appertivo is free during early access. Planned pricing is $39 for 30 days or $29 a month with weekly monitoring.")
           for q, a in HOME_FAQ]
    software = {"@type": "SoftwareApplication", "name": "Appertivo", "url": site + "/", "applicationCategory": "BusinessApplication", "operatingSystem": "Web",
                "applicationSubCategory": "Restaurant Menu Intelligence",
                "description": "See what nearby restaurants charge, discover menu opportunities and track changes in your market.",
                "publisher": {"@id": f"{site}/#org"}}
    if on_sale:
        software["offers"] = [{"@type": "Offer", "name": plan["title"], "price": plan["price"].replace("$", ""), "priceCurrency": "USD", "url": f"{site}/#pricing"}
                              for plan in offers if plan["available"]]
    graph = [
        {"@type": "Organization", "@id": f"{site}/#org", "name": "Appertivo", "url": site + "/",
         "logo": f"{site}/static/site/icons/icon-512.png"},
        {"@type": "WebSite", "@id": f"{site}/#website", "url": site + "/", "name": "Appertivo", "publisher": {"@id": f"{site}/#org"}},
        software,
        {"@type": "FAQPage", "mainEntity": [
            {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faq]},
    ]
    # `<` is escaped so the JSON cannot close the script tag.
    jsonld = json.dumps({"@context": "https://schema.org", "@graph": graph}).replace("<", "\\u003c")
    return render(request, "home.html", {"example_menu": example_menu, "jsonld": jsonld, "faq": faq, "plans": offers, "on_sale": on_sale})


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
        from apps.prospects.views import note_signup

        note_signup(request)
        send_welcome_email(user)
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        return redirect("onboarding")
    from apps.prospects.flow import session_prospect

    return render(request, "auth/signup.html", {"form": form, "prospect": session_prospect(request)})


def password_reset_sent(request):
    return render(request, "auth/password_reset_sent.html")


def password_reset_done(request):
    return render(request, "auth/password_reset_done.html")
