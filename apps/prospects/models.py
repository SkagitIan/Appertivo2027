from django.db import models


class Prospect(models.Model):
    """A restaurant we know from our own data (not a customer) and the outreach drafted for it: a preview page and one email,
    reviewed and sent by staff. Nothing is public or sent until staff approve."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Ready to review"
        APPROVED = "approved", "Approved (scheduled)"
        SENT = "sent", "Sent"
        SIGNED_UP = "signed_up", "Signed up"
        SKIPPED = "skipped", "Skipped"
        NO_HOOK = "no_hook", "Nothing solid to say"
        DNC = "dnc", "Do not contact"

    venue = models.OneToOneField("market_data.Venue", on_delete=models.CASCADE, related_name="prospect")
    slug = models.SlugField(max_length=90, unique=True)  # name plus a random suffix: not guessable, so nobody can list every restaurant's prices
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.DRAFT, db_index=True)
    email = models.CharField(max_length=254, blank=True)
    email_source = models.CharField(max_length=300, blank=True)  # the page of their own website the address came from, or "added by staff"
    subject = models.CharField(max_length=200, blank=True)
    body = models.TextField(blank=True)
    ai_copy = models.JSONField(default=dict, blank=True)  # reviewable, grounded copy suggestion; never sent automatically
    ai_copy_status = models.CharField(max_length=12, default="", blank=True)  # pending, ready, accepted, failed
    ai_copy_error = models.CharField(max_length=300, blank=True)
    ai_copy_generated_at = models.DateTimeField(null=True, blank=True)
    findings = models.JSONField(default=dict, blank=True)  # built from stored data by `build.py`; names are shown only as grounded preview proof
    quality_score = models.PositiveSmallIntegerField(null=True, blank=True)
    fit_score = models.PositiveSmallIntegerField(null=True, blank=True)
    score_breakdown = models.JSONField(default=dict, blank=True)
    selected = models.JSONField(default=list, blank=True)  # dish names shown on the preview and used in the email
    hook = models.CharField(max_length=300, blank=True)  # the dish the subject line is about
    note = models.CharField(max_length=500, blank=True)  # why there is no hook, or a staff note
    menu_id = models.PositiveIntegerField(null=True, blank=True)  # the ExtractedMenu the findings were built from
    scheduled_for = models.DateTimeField(null=True, blank=True, db_index=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    sent_how = models.CharField(max_length=12, blank=True)  # "app" or "manual" (sent from Gmail by hand)
    send_error = models.CharField(max_length=300, blank=True)
    visits = models.PositiveIntegerField(default=0)  # preview page views (mail scanners can add a few)
    first_visit_at = models.DateTimeField(null=True, blank=True)
    last_visit_at = models.DateTimeField(null=True, blank=True)
    clicked_at = models.DateTimeField(null=True, blank=True)
    signed_up_at = models.DateTimeField(null=True, blank=True)
    built_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.venue.name


class ProspectEvent(models.Model):
    """A small, first-party activity trail for the outreach funnel.

    These events intentionally describe the funnel, not the visitor. We do not
    store user agents, IP addresses, or arbitrary request data here. A preview
    visit is a useful signal but is not treated as a reliable email-open event:
    mail scanners and link previews can request the page too.
    """

    class Type(models.TextChoices):
        PREVIEW_VISITED = "preview_visited", "Preview visited"
        CTA_CLICKED = "cta_clicked", "CTA clicked"
        SIGNED_UP = "signed_up", "Signed up"
        EMAIL_SENT = "email_sent", "Email sent"
        EMAIL_TESTED = "email_tested", "Test email sent"
        UNSUBSCRIBED = "unsubscribed", "Unsubscribed"
        AI_COPY_GENERATED = "ai_copy_generated", "AI copy generated"
        AI_COPY_ACCEPTED = "ai_copy_accepted", "AI copy accepted"
        RESTAURANT_CONFIRMED = "restaurant_confirmed", "Restaurant confirmed"
        FIRST_REPORT_OPENED = "first_report_opened", "First report opened"

    prospect = models.ForeignKey(Prospect, on_delete=models.CASCADE, related_name="events")
    event_type = models.CharField(max_length=32, choices=Type.choices, db_index=True)
    source = models.CharField(max_length=32, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    occurred_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-occurred_at", "-id"]
        indexes = [
            models.Index(fields=["prospect", "-occurred_at"], name="prospects_p_prospec_b5d706_idx"),
            models.Index(fields=["event_type", "-occurred_at"], name="prospects_p_event_t_d99f31_idx"),
        ]

    def __str__(self):
        return f"{self.prospect} · {self.get_event_type_display()}"


class DoNotContact(models.Model):
    """Addresses that asked to stop (or that staff blocked). Checked before every send."""

    email = models.CharField(max_length=254, unique=True)
    reason = models.CharField(max_length=120, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.email
