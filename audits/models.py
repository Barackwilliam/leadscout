import uuid

from django.db import models
from django.utils import timezone


class Lead(models.Model):
    """A business that might become a client."""

    class Status(models.TextChoices):
        DISCOVERED = "discovered", "Discovered"
        AUDITED = "audited", "Audited"
        PREVIEW_READY = "preview_ready", "Preview ready"
        CONTACTED = "contacted", "Contacted"
        REPLIED = "replied", "Replied"
        NEGOTIATING = "negotiating", "Negotiating"
        WON = "won", "Won"
        LOST = "lost", "Lost"
        REJECTED = "rejected", "Not a fit"

    class Source(models.TextChoices):
        SELF_SCAN = "self_scan", "Scanned themselves"
        MANUAL = "manual", "Added by hand"
        MAPS = "maps", "Google Maps"
        DIRECTORY = "directory", "Directory import"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    business_name = models.CharField(max_length=255, blank=True)
    website = models.URLField(max_length=500, unique=True)
    industry = models.CharField(max_length=120, blank=True)
    city = models.CharField(max_length=120, blank=True)
    country = models.CharField(max_length=80, blank=True)

    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DISCOVERED)
    source = models.CharField(max_length=20, choices=Source.choices, default=Source.MANUAL)

    # Denormalised from the latest audit so the lead list sorts without joins.
    latest_score = models.PositiveSmallIntegerField(null=True, blank=True)
    opportunity = models.PositiveSmallIntegerField(null=True, blank=True)

    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-opportunity", "-created_at"]
        indexes = [
            models.Index(fields=["status", "-opportunity"]),
            models.Index(fields=["-created_at"]),
        ]

    def __str__(self):
        return self.business_name or self.website

    @property
    def latest_audit(self):
        return self.audits.order_by("-created_at").first()


class Audit(models.Model):
    """One run of the pipeline against one URL."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    lead = models.ForeignKey(Lead, related_name="audits", on_delete=models.CASCADE,
                             null=True, blank=True)

    requested_url = models.URLField(max_length=500)
    final_url = models.URLField(max_length=500, blank=True)
    depth = models.CharField(max_length=12, default="quick")

    ok = models.BooleanField(default=False)
    error = models.TextField(blank=True)

    page_title = models.CharField(max_length=255, blank=True)
    overall = models.PositiveSmallIntegerField(null=True, blank=True)
    grade = models.CharField(max_length=32, blank=True)
    headline = models.CharField(max_length=255, blank=True)

    score_design = models.PositiveSmallIntegerField(null=True, blank=True)
    score_mobile = models.PositiveSmallIntegerField(null=True, blank=True)
    score_speed = models.PositiveSmallIntegerField(null=True, blank=True)
    score_seo = models.PositiveSmallIntegerField(null=True, blank=True)
    score_trust = models.PositiveSmallIntegerField(null=True, blank=True)

    opportunity = models.PositiveSmallIntegerField(null=True, blank=True)
    opportunity_label = models.CharField(max_length=32, blank=True)
    critical_count = models.PositiveSmallIntegerField(default=0)

    findings = models.JSONField(default=list, blank=True)
    summary = models.TextField(blank=True)
    outreach_draft = models.TextField(blank=True)
    business_guess = models.JSONField(default=dict, blank=True)
    pagespeed = models.JSONField(default=dict, blank=True)

    screenshot_url = models.URLField(max_length=500, blank=True)

    fetch_ms = models.PositiveIntegerField(default=0)
    total_ms = models.PositiveIntegerField(default=0)

    # Where the request came from. Useful for rate limiting and for knowing
    # whether the owner scanned themselves.
    requester_ip = models.GenericIPAddressField(null=True, blank=True)
    captured_email = models.EmailField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["-created_at"]),
            models.Index(fields=["-opportunity"]),
        ]

    def __str__(self):
        return f"{self.final_url or self.requested_url} - {self.overall}"

    @classmethod
    def from_report(cls, report, *, lead=None, requester_ip=None, captured_email=""):
        card = report.scorecard
        obj = cls(
            lead=lead,
            requested_url=report.requested_url,
            final_url=report.url,
            depth=report.depth,
            ok=report.ok,
            error=report.error,
            page_title=report.page_title,
            findings=[f.as_dict() for f in report.findings],
            summary=report.summary,
            outreach_draft=report.outreach_draft,
            business_guess=report.business_guess or {},
            fetch_ms=report.fetch_ms,
            total_ms=report.total_ms,
            requester_ip=requester_ip,
            captured_email=captured_email,
        )
        if card:
            obj.overall = card.overall
            obj.grade = card.grade
            obj.headline = card.headline
            obj.score_design = card.scores.get("design")
            obj.score_mobile = card.scores.get("mobile")
            obj.score_speed = card.scores.get("speed")
            obj.score_seo = card.scores.get("seo")
            obj.score_trust = card.scores.get("trust")
            obj.opportunity = card.opportunity
            obj.opportunity_label = card.opportunity_label
            obj.critical_count = card.critical_count
        if report.pagespeed_mobile and report.pagespeed_mobile.ok:
            psi = report.pagespeed_mobile
            obj.pagespeed = {
                "performance": psi.performance,
                "accessibility": psi.accessibility,
                "best_practices": psi.best_practices,
                "seo": psi.seo,
                "lcp_ms": psi.lcp_ms,
                "cls": psi.cls,
                "tbt_ms": psi.tbt_ms,
                "opportunities": psi.opportunities,
            }
        return obj


class Preview(models.Model):
    """A single rebuilt hero section, published at a shareable URL.

    Deliberately not a whole site. One fold is enough to prove capability and
    cheap enough to send to fifty people; a full mockup for every lead is what
    makes this model lose money.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    lead = models.ForeignKey(Lead, related_name="previews", on_delete=models.CASCADE)
    audit = models.ForeignKey(Audit, null=True, blank=True,
                              related_name="previews", on_delete=models.SET_NULL)

    slug = models.SlugField(max_length=80, unique=True)

    business_name = models.CharField(max_length=120, blank=True)
    headline = models.CharField(max_length=140, blank=True)
    subheadline = models.CharField(max_length=240, blank=True)
    cta_label = models.CharField(max_length=40, blank=True)
    services = models.JSONField(default=list, blank=True)

    # Their own assets, reused. A generic template with a name pasted in reads
    # as spam; their own photo in a modern layout reads as real work.
    hero_image = models.URLField(max_length=600, blank=True)
    logo = models.URLField(max_length=600, blank=True)
    before_image = models.URLField(max_length=600, blank=True)

    phone = models.CharField(max_length=40, blank=True)
    whatsapp = models.CharField(max_length=40, blank=True)
    email = models.EmailField(blank=True)
    city = models.CharField(max_length=80, blank=True)

    industry = models.CharField(max_length=40, blank=True)
    palette = models.JSONField(default=dict, blank=True)

    # Views are the signal that the pitch landed. A preview opened three times
    # is a conversation waiting to happen.
    view_count = models.PositiveIntegerField(default=0)
    last_viewed_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.business_name or self.slug

    def register_view(self):
        self.view_count += 1
        self.last_viewed_at = timezone.now()
        self.save(update_fields=["view_count", "last_viewed_at"])

    @classmethod
    def make_slug(cls, base: str) -> str:
        from django.utils.text import slugify
        root = slugify(base)[:60] or "preview"
        slug, n = root, 2
        while cls.objects.filter(slug=slug).exists():
            slug = f"{root}-{n}"
            n += 1
        return slug


class Contact(models.Model):
    """Owner / decision maker. Confidence matters - a guessed email is not a
    found email, and treating them the same is how you get blacklisted."""

    class Confidence(models.TextChoices):
        CONFIRMED = "confirmed", "Confirmed"
        FOUND = "found", "Found on site"
        GUESSED = "guessed", "Pattern guess"

    lead = models.ForeignKey(Lead, related_name="contacts", on_delete=models.CASCADE)
    name = models.CharField(max_length=160, blank=True)
    role = models.CharField(max_length=120, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=40, blank=True)
    whatsapp = models.CharField(max_length=40, blank=True)
    linkedin = models.URLField(max_length=400, blank=True)

    confidence = models.CharField(max_length=12, choices=Confidence.choices,
                                  default=Confidence.FOUND)
    source_note = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name or self.email or self.phone or "unnamed contact"


class Outreach(models.Model):
    class Channel(models.TextChoices):
        WHATSAPP = "whatsapp", "WhatsApp"
        EMAIL = "email", "Email"
        PHONE = "phone", "Phone call"
        INPERSON = "inperson", "In person"

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        SENT = "sent", "Sent"
        REPLIED = "replied", "Replied"
        BOUNCED = "bounced", "Bounced"
        IGNORED = "ignored", "No response"

    lead = models.ForeignKey(Lead, related_name="outreach", on_delete=models.CASCADE)
    contact = models.ForeignKey(Contact, null=True, blank=True, on_delete=models.SET_NULL)
    channel = models.CharField(max_length=12, choices=Channel.choices)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.DRAFT)
    subject = models.CharField(max_length=255, blank=True)
    body = models.TextField()
    preview_url = models.URLField(max_length=500, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    replied_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def mark_sent(self):
        self.status = self.Status.SENT
        self.sent_at = timezone.now()
        self.save(update_fields=["status", "sent_at"])
        self.lead.status = Lead.Status.CONTACTED
        self.lead.save(update_fields=["status"])
