from django.contrib import admin, messages
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import format_html

from .models import Audit, Contact, Lead, Outreach, PipelineState, PitchPoster, Preview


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
