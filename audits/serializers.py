from rest_framework import serializers

from .models import Audit, Contact, Lead, Outreach


class PublicAuditSerializer(serializers.ModelSerializer):
    """What a business owner is allowed to see about their own site.
    Deliberately excludes opportunity scoring and the outreach draft."""

    scores = serializers.SerializerMethodField()
    issues = serializers.SerializerMethodField()

    class Meta:
        model = Audit
        fields = [
            "id", "final_url", "page_title", "overall", "grade", "headline",
            "scores", "issues", "summary", "critical_count", "created_at",
        ]

    def get_scores(self, obj):
        return {
            "design": obj.score_design,
            "mobile": obj.score_mobile,
            "speed": obj.score_speed,
            "seo": obj.score_seo,
            "trust": obj.score_trust,
        }

    def get_issues(self, obj):
        return [
            {k: f.get(k) for k in ("code", "severity", "title", "detail", "fix")}
            for f in (obj.findings or []) if f.get("penalty", 0) > 0
        ][:10]


class AuditSerializer(PublicAuditSerializer):
    """Full internal view."""

    class Meta(PublicAuditSerializer.Meta):
        fields = PublicAuditSerializer.Meta.fields + [
            "lead", "requested_url", "depth", "ok", "error", "opportunity",
            "opportunity_label", "findings", "outreach_draft", "business_guess",
            "pagespeed", "screenshot_url", "fetch_ms", "total_ms", "captured_email",
        ]


class ContactSerializer(serializers.ModelSerializer):
    class Meta:
        model = Contact
        fields = "__all__"


class OutreachSerializer(serializers.ModelSerializer):
    class Meta:
        model = Outreach
        fields = "__all__"


class LeadSerializer(serializers.ModelSerializer):
    contacts = ContactSerializer(many=True, read_only=True)
    latest_audit = serializers.SerializerMethodField()

    class Meta:
        model = Lead
        fields = [
            "id", "business_name", "website", "industry", "city", "country",
            "status", "source", "latest_score", "opportunity", "notes",
            "contacts", "latest_audit", "created_at", "updated_at",
        ]

    def get_latest_audit(self, obj):
        audit = obj.latest_audit
        return AuditSerializer(audit).data if audit else None


class LeadListSerializer(serializers.ModelSerializer):
    """Slim version for the dashboard table - no nested audit payload."""

    class Meta:
        model = Lead
        fields = [
            "id", "business_name", "website", "industry", "city", "status",
            "latest_score", "opportunity", "updated_at",
        ]


class ScanRequestSerializer(serializers.Serializer):
    url = serializers.CharField(max_length=500)
    email = serializers.EmailField(required=False, allow_blank=True)
    depth = serializers.ChoiceField(
        choices=["quick", "standard"], required=False, default="quick"
    )
