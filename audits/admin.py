from django import forms
from django.contrib import admin, messages
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import format_html

from .models import (Audit, Contact, Evidence, Lead, LeadSite, Outreach, PipelineState, PitchPoster, Preview,
                     SiteTemplate)


class ContactInline(admin.TabularInline):
    model = Contact
    extra = 0


class AuditInline(admin.TabularInline):
    model = Audit
    extra = 0
    fields = ("created_at", "overall", "grade", "opportunity_label", "critical_count")
    readonly_fields = fields
    can_delete = False
    show_change_link = True

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Lead)
class LeadAdmin(admin.ModelAdmin):
    list_display = ("business_name", "website", "city", "score_badge",
                    "opportunity_badge", "status", "updated_at")
    list_filter = ("status", "source", "opted_out", "city", "industry")
    search_fields = ("business_name", "website", "city", "notes", "phone", "email")
    inlines = [ContactInline, AuditInline]
    readonly_fields = ("created_at", "updated_at")
    change_list_template = "admin/audits/lead/change_list.html"
    actions = ["site_from_template", "site_from_ai"]

    def _make_sites(self, request, queryset, source):
        from . import pipeline_actions
        done, failed = 0, []
        for lead in queryset[:5 if source == "ai" else 20]:
            try:
                pipeline_actions.apply(lead, f"site_{source}")
                done += 1
            except pipeline_actions.ActionError as exc:
                failed.append(f"{lead}: {exc}")
        if done and source == "ai":
            messages.success(request, f"AI inaandaa tovuti {done}. Ziangalie baada ya dakika moja.")
        elif done:
            messages.success(request, f"Tovuti za mfano {done} zimetengenezwa.")
        for line in failed:
            messages.warning(request, line)

    @admin.action(description="Tengeneza tovuti ya mfano kwa template")
    def site_from_template(self, request, queryset):
        self._make_sites(request, queryset, "template")

    @admin.action(description="Tengeneza tovuti ya mfano kwa AI")
    def site_from_ai(self, request, queryset):
        self._make_sites(request, queryset, "ai")

    def get_urls(self):
        custom = [
            path("board/", self.admin_site.admin_view(self.board_view), name="audits_lead_board"),
            path("board/run/", self.admin_site.admin_view(self.run_view), name="audits_lead_run"),
            path("<uuid:lead_id>/act/", self.admin_site.admin_view(self.act_view),
                 name="audits_lead_act"),
        ]
        return custom + super().get_urls()

    def board_view(self, request):
        from . import pipeline_board
        from .pipeline_actions import ACTIONS
        context = {
            **self.admin_site.each_context(request),
            "title": "Ubao wa wateja",
            "board": pipeline_board.overview(per_stage=40),
            "actions_sw": ACTIONS,
            "opts": self.model._meta,
        }
        return TemplateResponse(request, "admin/audits/pipeline_board.html", context)

    def run_view(self, request):
        if request.method != "POST":
            return redirect("admin:audits_lead_board")
        from . import lead_pipeline
        lead_pipeline.start_now()
        messages.info(request, "Hatua moja ya mfumo imeanza. Onyesha upya ukurasa baada ya dakika moja.")
        return redirect("admin:audits_lead_board")

    def act_view(self, request, lead_id):
        if request.method != "POST":
            return redirect("admin:audits_lead_board")
        from . import pipeline_actions
        lead = get_object_or_404(Lead, pk=lead_id)
        action = request.POST.get("action", "")
        try:
            pipeline_actions.apply(lead, action, outreach_id=request.POST.get("outreach_id"))
            messages.success(request, f"{lead}: {pipeline_actions.ACTIONS.get(action, action)}")
        except pipeline_actions.ActionError as exc:
            messages.error(request, f"{lead}: {exc}")
        return redirect(reverse("admin:audits_lead_board") + f"#lead-{lead.pk}")

    @admin.display(description="Score", ordering="latest_score")
    def score_badge(self, obj):
        if obj.latest_score is None:
            return "—"
        colour = "#B4432E" if obj.latest_score < 40 else "#C77B26" if obj.latest_score < 70 else "#2C6E63"
        return format_html('<b style="color:{}">{}</b>', colour, obj.latest_score)

    @admin.display(description="Opportunity", ordering="opportunity")
    def opportunity_badge(self, obj):
        if obj.opportunity is None:
            return "—"
        return format_html("<b>{}</b>", obj.opportunity)


@admin.register(Audit)
class AuditAdmin(admin.ModelAdmin):
    list_display = ("final_url", "overall", "grade", "opportunity_label",
                    "critical_count", "depth", "created_at")
    list_filter = ("ok", "depth", "grade", "opportunity_label")
    search_fields = ("requested_url", "final_url", "page_title", "captured_email")
    readonly_fields = [f.name for f in Audit._meta.fields]


@admin.register(Evidence)
class EvidenceAdmin(admin.ModelAdmin):
    """Phone photos from Google PageSpeed. Read-only: the error column says
    why a photo didn't come (e.g. a missing or used-up PageSpeed key)."""
    list_display = ("audit", "status", "error", "created_at", "finished_at")
    list_filter = ("status",)
    readonly_fields = ("audit", "status", "error", "mime", "width", "height",
                       "marks", "notes", "metrics", "created_at", "finished_at")
    exclude = ("image",)

    def has_add_permission(self, request):
        return False


@admin.register(Contact)
class ContactAdmin(admin.ModelAdmin):
    list_display = ("name", "lead", "email", "phone", "confidence")
    list_filter = ("confidence",)
    search_fields = ("name", "email", "phone")


@admin.register(Outreach)
class OutreachAdmin(admin.ModelAdmin):
    list_display = ("lead", "channel", "to_address", "status", "sent_at", "created_at")
    list_filter = ("channel", "status")
    search_fields = ("to_address", "body", "lead__business_name")


@admin.register(PipelineState)
class PipelineStateAdmin(admin.ModelAdmin):
    list_display = ("__str__", "enabled", "discovered_today", "discover_per_day",
                    "last_step_at", "last_step_summary")
    readonly_fields = ("cursor", "day", "discovered_today", "locked_until", "last_step_at",
                       "last_step_summary", "last_error")

    def has_add_permission(self, request):
        return not PipelineState.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PitchPoster)
class PitchPosterAdmin(admin.ModelAdmin):
    list_display = ("lead", "open_link", "created_at")
    readonly_fields = ("lead", "content_type", "created_at")
    exclude = ("image",)

    @admin.display(description="Poster")
    def open_link(self, obj):
        return format_html('<a href="/pitch/{}.jpg" target="_blank">Fungua</a>', obj.pk)


@admin.register(Preview)
class PreviewAdmin(admin.ModelAdmin):
    list_display = ("business_name", "open_link", "industry", "view_count",
                    "last_viewed_at", "created_at")
    list_filter = ("industry", "created_at")
    search_fields = ("business_name", "slug", "headline")
    readonly_fields = ("view_count", "last_viewed_at", "created_at")

    @admin.display(description="Preview")
    def open_link(self, obj):
        return format_html('<a href="/p/{}/" target="_blank">/p/{}/</a>',
                           obj.slug, obj.slug)


class SiteTemplateForm(forms.ModelForm):
    zip_file = forms.FileField(
        required=False, label="Zip ya template",
        help_text="Zip yenye index.html na css/js/picha zake. Weka {{jina}}, {{simu}}, {{mji}}, "
                  "{{aina}}, {{whatsapp_link}}, {{simu_link}}, {{ramani_link}}, {{rangi}}, "
                  "{{kitufe}} mahali pa taarifa za biashara. Ukipakia upya, mafaili ya zamani "
                  "yanabadilishwa.")

    class Meta:
        model = SiteTemplate
        fields = ("name", "groups", "active", "note")

    def clean_zip_file(self):
        from .sites import TemplateError, read_zip
        upload = self.cleaned_data.get("zip_file")
        if not upload:
            if not self.instance.pk:
                raise forms.ValidationError("Pakia zip ya template.")
            return None
        try:
            self._files = read_zip(upload.read())
        except TemplateError as exc:
            raise forms.ValidationError(str(exc))
        return upload


@admin.register(SiteTemplate)
class SiteTemplateAdmin(admin.ModelAdmin):
    form = SiteTemplateForm
    list_display = ("name", "groups", "active", "uses", "file_count", "sample_link")
    list_filter = ("active",)
    readonly_fields = ("uses", "created_at", "sample_link", "file_list")

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        files = getattr(form, "_files", None)
        if files:
            from .sites import save_files
            n = save_files(obj, files)
            messages.success(request, f"Mafaili {n} ya template yamehifadhiwa.")

    def file_count(self, obj):
        return obj.files.count()
    file_count.short_description = "Mafaili"

    def sample_link(self, obj):
        if not obj.pk:
            return "-"
        return format_html('<a href="/kiolezo/{}/" target="_blank">Tazama kwa biashara ya mfano</a>',
                           obj.pk)
    sample_link.short_description = "Hakiki"

    def file_list(self, obj):
        rows = list(obj.files.values_list("path", "size")[:60])
        return format_html("<br>".join(f"{p} ({s // 1024} KB)" for p, s in rows)) if rows else "-"
    file_list.short_description = "Mafaili yaliyomo"


@admin.register(LeadSite)
class LeadSiteAdmin(admin.ModelAdmin):
    list_display = ("lead", "source", "template", "view_count", "last_viewed_at", "open_link")
    list_filter = ("source",)
    search_fields = ("lead__business_name",)
    readonly_fields = ("lead", "view_count", "last_viewed_at", "created_at", "updated_at",
                       "open_link")
    fields = ("lead", "source", "template", "html", "open_link", "view_count",
              "last_viewed_at", "created_at", "updated_at")

    def open_link(self, obj):
        return format_html('<a href="/mfano/{}/" target="_blank">Fungua tovuti ya mfano</a>', obj.pk)
    open_link.short_description = "Link"

    def has_add_permission(self, request):
        return False
