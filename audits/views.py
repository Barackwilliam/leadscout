import logging

from django.shortcuts import render
from rest_framework import status, viewsets
from rest_framework.decorators import action, api_view, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from .engine import pipeline
from .models import Audit, Contact, Lead, Outreach, Preview
from .serializers import (
    AuditSerializer, ContactSerializer, LeadListSerializer, LeadSerializer,
    OutreachSerializer, PublicAuditSerializer, ScanRequestSerializer,
)
from .services import (
    capture_contact, client_ip, rate_limit_ok, recent_audit, run_and_store,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Public: the free scanner on jamiitek.com
# ---------------------------------------------------------------------------

def scan_page(request):
    """Renders the public tool. All the work happens via the API below."""
    from django.conf import settings
    return render(request, "audits/scan.html", {
        "contact_whatsapp": getattr(settings, "CONTACT_WHATSAPP", ""),
        "contact_email": getattr(settings, "CONTACT_EMAIL", ""),
        "contact_name": getattr(settings, "CONTACT_NAME", "JamiiTek"),
    })


def preview_page(request, slug):
    """Public by design - the whole point is that you can send the link.
    Unlisted rather than secret: noindex, and the slug is the only way in."""
    from django.conf import settings
    from django.shortcuts import get_object_or_404
    from urllib.parse import quote

    preview = get_object_or_404(Preview, slug=slug)
    preview.register_view()

    audit = preview.audit
    fixes = []
    if audit:
        fixes = [f for f in (audit.findings or [])
                 if f.get("penalty", 0) > 0 and f.get("fix")][:4]

    message = quote(
        f"Hi, I saw the redesign concept for {preview.business_name}. "
        f"Can we talk about building it?"
    )

    return render(request, "audits/preview.html", {
        "preview": preview,
        "domain": preview.lead.website,
        "fixes": fixes,
        "wa_message": message,
        "contact_whatsapp": getattr(settings, "CONTACT_WHATSAPP", ""),
        "contact_email": getattr(settings, "CONTACT_EMAIL", ""),
        "contact_name": getattr(settings, "CONTACT_NAME", "JamiiTek"),
    })


@api_view(["POST"])
@permission_classes([AllowAny])
def public_scan(request):
    serializer = ScanRequestSerializer(data=request.data)
    if not serializer.is_valid():
        return Response(
            {"error": "Enter a website address to scan."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    ip = client_ip(request)
    url = serializer.validated_data["url"]
    email = serializer.validated_data.get("email", "")

    # Honeypot: a hidden field no human ever fills. Bots fill everything.
    # Return a plausible-looking error rather than revealing the trap.
    if request.data.get("company"):
        return Response({"error": "That check didn't go through."},
                        status=status.HTTP_400_BAD_REQUEST)

    # Someone giving their email is finishing a scan they already paid for with
    # a rate-limit slot. Charging them twice would block the exact conversion
    # this endpoint exists to produce.
    if not email and not rate_limit_ok(ip):
        return Response(
            {"error": "That's a lot of scans. Try again in an hour."},
            status=status.HTTP_429_TOO_MANY_REQUESTS,
        )

    depth = pipeline.STANDARD if email else pipeline.QUICK

    cached = recent_audit(url)
    if cached and not email:
        return Response(PublicAuditSerializer(cached).data)

    try:
        audit = run_and_store(
            url, depth=depth, requester_ip=ip, captured_email=email,
            source=Lead.Source.SELF_SCAN,
        )
    except Exception:
        logger.exception("Scan failed unexpectedly for %s", url)
        return Response(
            {"error": "Something broke on our side. Try again in a moment."},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    if not audit.ok:
        return Response({"error": audit.error}, status=status.HTTP_400_BAD_REQUEST)

    if email:
        try:
            capture_contact(audit, email)
        except Exception:
            # A contact-saving failure must never cost the visitor their report.
            logger.exception("Could not save contact for %s", email)

    return Response(PublicAuditSerializer(audit).data)


# ---------------------------------------------------------------------------
# Internal API: what JamiiTek's dashboard will call
# ---------------------------------------------------------------------------

class LeadViewSet(viewsets.ModelViewSet):
    queryset = Lead.objects.prefetch_related("contacts").all()
    permission_classes = [IsAuthenticated]

    def get_serializer_class(self):
        return LeadListSerializer if self.action == "list" else LeadSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        params = self.request.query_params

        if status_filter := params.get("status"):
            qs = qs.filter(status=status_filter)
        if city := params.get("city"):
            qs = qs.filter(city__icontains=city)
        if industry := params.get("industry"):
            qs = qs.filter(industry__icontains=industry)
        if min_opp := params.get("min_opportunity"):
            try:
                qs = qs.filter(opportunity__gte=int(min_opp))
            except ValueError:
                pass
        if search := params.get("q"):
            qs = qs.filter(business_name__icontains=search)
        return qs

    @action(detail=True, methods=["post"])
    def rescan(self, request, pk=None):
        """Re-run the pipeline. Pass depth=deep for the full PageSpeed + AI pass."""
        lead = self.get_object()
        depth = request.data.get("depth", pipeline.STANDARD)
        audit = run_and_store(
            lead.website, depth=depth, attach_lead=True,
            business_name=lead.business_name, source=lead.source,
        )
        return Response(AuditSerializer(audit).data)

    @action(detail=True, methods=["post"])
    def make_preview(self, request, pk=None):
        """Generate the before/after hero. Costs a fetch and an LLM call, so
        it's an explicit action rather than part of every audit."""
        from .services import build_preview
        lead = self.get_object()
        try:
            preview = build_preview(lead)
        except Exception as exc:
            logger.exception("Preview build failed for %s", lead.website)
            return Response({"error": exc.__class__.__name__},
                            status=status.HTTP_400_BAD_REQUEST)
        return Response({
            "slug": preview.slug,
            "url": request.build_absolute_uri(f"/p/{preview.slug}/"),
            "headline": preview.headline,
            "business_name": preview.business_name,
        })

    @action(detail=False, methods=["get"])
    def stats(self, request):
        """Dashboard summary tiles."""
        from django.db.models import Avg, Count

        by_status = dict(
            Lead.objects.values_list("status").annotate(n=Count("id"))
        )
        return Response({
            "total": Lead.objects.count(),
            "by_status": by_status,
            "hot": Lead.objects.filter(opportunity__gte=75).count(),
            "avg_score": Lead.objects.exclude(latest_score=None)
                                     .aggregate(a=Avg("latest_score"))["a"],
            "audits_run": Audit.objects.count(),
            "self_scans": Audit.objects.exclude(captured_email="").count(),
        })


class AuditViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Audit.objects.select_related("lead").all()
    serializer_class = AuditSerializer
    permission_classes = [IsAuthenticated]


class ContactViewSet(viewsets.ModelViewSet):
    queryset = Contact.objects.select_related("lead").all()
    serializer_class = ContactSerializer
    permission_classes = [IsAuthenticated]


class OutreachViewSet(viewsets.ModelViewSet):
    queryset = Outreach.objects.select_related("lead", "contact").all()
    serializer_class = OutreachSerializer
    permission_classes = [IsAuthenticated]

    @action(detail=True, methods=["post"])
    def mark_sent(self, request, pk=None):
        obj = self.get_object()
        obj.mark_sent()
        return Response(OutreachSerializer(obj).data)
