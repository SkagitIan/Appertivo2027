from django.contrib import admin, messages
from django.http import HttpResponse
from django.urls import path
from django.utils.html import format_html, format_html_join

from .models import SynthesisRun


@admin.register(SynthesisRun)
class SynthesisRunAdmin(admin.ModelAdmin):
    list_display = ("subject", "status", "model", "estimated_input_tokens", "ai_calls", "kept", "dropped_count", "created_at")
    list_filter = ("status",)
    actions = ["recheck"]
    readonly_fields = ("id", "subject", "status", "provider", "model", "prompt_version", "pack_hash", "pack_sections", "estimated_input_tokens", "ai_calls", "cached_from", "usage",
                       "notes", "workings_view", "category_view", "result", "dropped_view", "numbers_needed", "data_gaps", "pack_link", "created_at", "started_at", "finished_at")
    fields = readonly_fields
    exclude = ("raw_output", "pack_text", "findings", "dropped", "categories", "workings")

    @admin.action(description="Re-check the saved answer with the current checks (free, no AI call)")
    def recheck(self, request, queryset):
        from apps.market_synthesis.services.pack import build_pack
        from apps.market_synthesis.services.runner import _apply

        for run in queryset:
            if not run.raw_output:
                self.message_user(request, f"{run}: no saved answer to check.", messages.WARNING)
                continue
            pack = build_pack(run.subject, list(run.competitors.all()))
            if pack["hash"] != run.pack_hash:
                self.message_user(request, f"{run}: the stored data changed since this run, so its ids no longer match. Run it again instead.", messages.WARNING)
                continue
            _apply(run, run.raw_output, pack)
            run.save()
            self.message_user(request, f"{run}: re-checked. {len(run.findings)} findings kept, {len(run.dropped)} dropped.", messages.SUCCESS)

    def has_add_permission(self, request):
        return False

    @admin.display(description="Kept")
    def kept(self, obj):
        return len(obj.findings)

    @admin.display(description="Dropped")
    def dropped_count(self, obj):
        return len(obj.dropped)

    @admin.display(description="Cross-references the model listed first (checked ids)")
    def workings_view(self, obj):
        return format_html_join("", "<div style='margin:0 0 6px'>{} <small>[{}]</small></div>", ((w["join"], ", ".join(w["evidence_ids"])) for w in obj.workings)) or "-"

    @admin.display(description="By category (checked against the pack)")
    def category_view(self, obj):
        def points(items):
            return format_html_join("", "<li>{} <small>[{}]</small></li>", ((p["point"], ", ".join(p["evidence_ids"])) for p in items)) if items else format_html("<li><i>none</i></li>")

        return format_html_join("", "<div style='margin:0 0 18px'><b style='font-size:1.05em'>{}</b> &nbsp;<small>{}{}</small><br>{}<br><b>Good</b><ul>{}</ul><b>Bad</b><ul>{}</ul><b>Versus competitors</b><ul>{}</ul></div>",
            ((c["category"], str(c["verdict"]).replace("_", " "), " · thin evidence" if c.get("evidence_is_thin") else "", c["summary"], points(c["good"]), points(c["bad"]), points(c["versus_competitors"]))
             for c in obj.categories)) or "-"

    @admin.display(description="Priority findings (checked against the pack)")
    def result(self, obj):
        return format_html_join("", "<div style='margin:0 0 14px'><b>{}</b><br>{}<br><i>Why it matters:</i> {}<br><i>Test (hypothesis):</i> {}<br><i>Question for the owner:</i> {}<br><small>Evidence: {} · Confidence: {} ({})<br>Numbers: {}</small></div>",
            ((f"[{f.get('lens', 'open prompt').replace('_', ' ')}]{(' surprise ' + str(f['surprise_score']) + '/5, owner already knows: ' + f.get('owner_already_knows', '?') + '. ' + f.get('why_surprising', '')) if f.get('surprise_score') else ''} {f['title']}", f["what_the_data_shows"], f["why_it_matters"], f["suggested_test"], f.get("question_for_owner") or "-", ", ".join(f["evidence_ids"]), f["confidence_level"], f["confidence_reason"],
              "; ".join(f"{n['label']}={n['value']}" for n in f["numbers_used"]) or "-") for f in obj.findings)) or "-"

    @admin.display(description="Dropped by the checks (and why)")
    def dropped_view(self, obj):
        return format_html_join("", "<div style='margin:0 0 10px'><b>{}</b><br><small>{}</small></div>", ((d["finding"].get("title", ""), d["reason"]) for d in obj.dropped)) or "-"

    @admin.display(description="Pack")
    def pack_link(self, obj):
        return format_html('<a href="{}">Download the exact text sent to the model</a>', f"pack/{obj.pk}/") if obj.pack_text else "-"

    def get_urls(self):
        return [path("pack/<uuid:pk>/", self.admin_site.admin_view(self.pack_view), name="market_synthesis_pack"), *super().get_urls()]

    def pack_view(self, request, pk):
        run = self.get_object(request, str(pk))
        response = HttpResponse(run.pack_text if run else "", content_type="text/plain; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="market-pack-{pk}.txt"'
        return response
