from django.contrib import admin
from django.utils.html import format_html

from .models import Audit, Contact, Lead, Outreach, Preview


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
    list_filter = ("status", "source", "country", "city", "industry")
    search_fields = ("business_name", "website", "city", "notes")
    inlines = [ContactInline, AuditInline]
    readonly_fields = ("created_at", "updated_at")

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
    list_display = ("lead", "channel", "status", "sent_at", "created_at")
    list_filter = ("channel", "status")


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
