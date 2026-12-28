import uuid

from django.db import models
from django.utils import timezone


class Lead(models.Model):
    """A business that might become a client."""

    class Status(models.TextChoices):
        DISCOVERED = "discovered", "Discovered"
        AUDITED = "audited", "Audited"
        PREVIEW_READY = "preview_ready", "Preview ready"
        DRAFTED = "drafted", "Message drafted"
        CONTACTED = "contacted", "Contacted"
        REPLIED = "replied", "Replied"
        NEGOTIATING = "negotiating", "Negotiating"
        WON = "won", "Won"
        LOST = "lost", "Lost"
        REJECTED = "rejected", "Not a fit"
        OPTED_OUT = "opted_out", "Asked not to be contacted"

    class Source(models.TextChoices):
        SELF_SCAN = "self_scan", "Scanned themselves"
        MANUAL = "manual", "Added by hand"
        MAPS = "maps", "Google Maps"
        DIRECTORY = "directory", "Directory import"
        OSM = "osm", "OpenStreetMap"
        OVERTURE = "overture", "Overture Maps"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    business_name = models.CharField(max_length=255, blank=True)
    # Blank for a business that has no website at all - often the best lead.
    website = models.URLField(max_length=500, blank=True, default="")
    industry = models.CharField(max_length=120, blank=True)
    city = models.CharField(max_length=120, blank=True)
    country = models.CharField(max_length=80, blank=True)

    # Public business details from the listing the lead was found in.
    osm_ref = models.CharField(max_length=40, blank=True, default="",
                               help_text="OpenStreetMap element, e.g. node/123")
    category = models.CharField(max_length=80, blank=True, default="")
    phone = models.CharField(max_length=40, blank=True, default="")
    whatsapp = models.CharField(max_length=20, blank=True, default="")
    email = models.EmailField(blank=True, default="")
    address = models.CharField(max_length=255, blank=True, default="")
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)

    # Set when the business says it doesn't want messages. Nothing is ever
    # drafted for an opted-out lead again.
    opted_out = models.BooleanField(default=False)
    # William found the number isn't on WhatsApp: reach it by SMS or a call.
    no_whatsapp = models.BooleanField(default=False)
    pipeline_note = models.CharField(max_length=255, blank=True, default="")
    # The website was guessed from the email's own domain (the listing had none).
    website_from_email = models.BooleanField(default=False)
    # Photo addresses from the business's own website, for its sample site
    # (William, Dec 28 2026). None = not looked yet, [] = looked, none found.
    photos = models.JSONField(null=True, blank=True, default=None)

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
        constraints = [
            models.UniqueConstraint(fields=["website"], condition=~models.Q(website=""),
                                    name="lead_website_unique_when_set"),
            models.UniqueConstraint(fields=["osm_ref"], condition=~models.Q(osm_ref=""),
                                    name="lead_osm_ref_unique_when_set"),
        ]

    def __str__(self):
        return self.business_name or self.website or self.osm_ref

    @property
    def has_website(self) -> bool:
        return bool(self.website)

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


class Evidence(models.Model):
    """Photo evidence for one audit: a real phone screenshot from Google
    PageSpeed with each problem marked on it (engine/evidence.py).

    Made in the background after a public scan, because Google takes 20-40 s.
    The picture is stored in the database itself, so it needs no file storage
    and no paid service; a full-page phone screenshot is usually 50-400 KB.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        READY = "ready", "Ready"
        FAILED = "failed", "Failed"

    audit = models.OneToOneField(Audit, related_name="evidence", on_delete=models.CASCADE)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    error = models.CharField(max_length=200, blank=True)

    image = models.BinaryField(blank=True, default=b"")
    mime = models.CharField(max_length=20, blank=True)
    width = models.PositiveIntegerField(default=0)
    height = models.PositiveIntegerField(default=0)

    marks = models.JSONField(default=list, blank=True)
    notes = models.JSONField(default=list, blank=True)
    metrics = models.JSONField(default=dict, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name_plural = "evidence"

    def __str__(self):
        return f"Evidence for {self.audit_id} ({self.status})"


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
        SMS = "sms", "SMS"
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
    # Phone number (digits, country code first) or email address it goes to.
    to_address = models.CharField(max_length=160, blank=True, default="")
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


DEFAULT_SKIP_DOMAINS = (
    "jamiitek.com,jamiitek.co.tz,sakinah.co.tz,zanzibarafterdark.com,charlesacademy.co.tz,"
    "sunriseandsunsetsafaris.com,mmexy.com,tryvis.co.tz,eastafricaagrohub.co.tz,"
    "rinatourstanzania.com,hikerstore.co.tz,pendoessence.co.tz,developmentppsolution.co.tz,"
    "kilimocom.ct.ws,kilimocom.store,nalalahouse.com,wemasatanzania.org,mudandaza.com,"
    "wlife.online,kilimoni.co.tz"
)


class PipelineState(models.Model):
    """Settings and progress of the background lead pipeline. One row (pk=1).

    The pipeline runs inside the web service in small steps, each started by an
    ordinary request (the uptime monitor's ping is enough), so it needs no paid
    worker or cron. Edit this row in the admin to change cities or pause it.
    """

    enabled = models.BooleanField(default=True)
    cities = models.TextField(
        default=("Dar es Salaam,Arusha,Mwanza,Dodoma,Zanzibar,Moshi,Mbeya,Morogoro,Tanga,"
                 "Iringa,Tabora,Kigoma,Mtwara,Lindi,Musoma,Bukoba,Shinyanga,Singida,Songea,"
                 "Sumbawanga,Geita,Kahama,Babati,Njombe,Kibaha"),
        help_text="Comma-separated. Must be cities the finder knows (see engine/discovery.py).",
    )
    groups = models.TextField(
        default="hotels,food,health,shops,offices,schools,trades",
        help_text="Comma-separated business groups to search.",
    )
    discover_per_day = models.PositiveSmallIntegerField(default=300)
    audits_per_step = models.PositiveSmallIntegerField(default=3)
    drafts_per_step = models.PositiveSmallIntegerField(default=5)
    step_every_minutes = models.PositiveSmallIntegerField(default=5)
    search_every_minutes = models.PositiveSmallIntegerField(
        default=5, help_text="Minimum gap between OpenStreetMap searches (fair use).")
    skip_domains = models.TextField(
        default=DEFAULT_SKIP_DOMAINS, blank=True,
        help_text="Comma-separated. JamiiTek's own sites and clients: never audited "
                  "as leads, never drafted.",
    )
    next_search_at = models.DateTimeField(null=True, blank=True)
    # Overture Maps (audits/engine/overture.py): a monthly copy of Tanzanian
    # businesses, fed into the board a few at a time.
    overture_enabled = models.BooleanField(default=True)
    overture_per_step = models.PositiveSmallIntegerField(
        default=20, help_text="Overture businesses added to the board per step (within the daily limit).")
    overture_release = models.CharField(max_length=40, blank=True, default="")
    overture_imported_at = models.DateTimeField(null=True, blank=True)
    overture_started_at = models.DateTimeField(null=True, blank=True)
    overture_note = models.CharField(max_length=255, blank=True, default="")
    site_source = models.CharField(
        max_length=12, default="auto",
        choices=[("auto", "Template ikifaa, vinginevyo ya msingi (AI kwa kitufe tu)"),
                 ("template", "Template tu (au ya msingi)"),
                 ("ai", "AI (au ya msingi)"),
                 ("off", "Usitengeneze tovuti za mfano")],
        help_text="How each lead's sample website is made before its message is drafted.",
    )

    cursor = models.PositiveIntegerField(default=0)
    day = models.DateField(null=True, blank=True)
    discovered_today = models.PositiveIntegerField(default=0)

    locked_until = models.DateTimeField(null=True, blank=True)
    last_step_at = models.DateTimeField(null=True, blank=True)
    last_step_summary = models.CharField(max_length=255, blank=True, default="")
    last_error = models.TextField(blank=True, default="")

    class Meta:
        verbose_name = "pipeline settings"
        verbose_name_plural = "pipeline settings"

    def __str__(self):
        return "Lead pipeline"

    @classmethod
    def load(cls) -> "PipelineState":
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def city_list(self):
        return [c.strip() for c in self.cities.split(",") if c.strip()]

    def group_list(self):
        return [g.strip() for g in self.groups.split(",") if g.strip()]

    def skip_list(self):
        return [d.strip().lower().removeprefix("www.") for d in self.skip_domains.split(",")
                if d.strip()]

    def is_skipped(self, url: str) -> bool:
        from urllib.parse import urlparse
        host = (urlparse(url).hostname or "").lower().removeprefix("www.")
        return bool(host) and any(host == d or host.endswith("." + d) for d in self.skip_list())


class PitchPoster(models.Model):
    """A sample social-media poster for a lead, made by JamiiTek Studio."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    lead = models.OneToOneField(Lead, related_name="poster", on_delete=models.CASCADE)
    image = models.BinaryField()
    content_type = models.CharField(max_length=40, default="image/jpeg")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Poster for {self.lead}"


class SiteTemplate(models.Model):
    """A website template uploaded as a zip (index.html plus its css, js and
    images). Placeholders such as {{jina}} and {{simu}} are filled with each
    business's own details when its sample site is opened. See audits/sites.py."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    groups = models.CharField(
        max_length=200, default="zote",
        help_text="Comma-separated business groups it suits: hotels, food, health, shops, "
                  "offices, schools, trades. 'zote' means any.")
    active = models.BooleanField(default=True)
    uses = models.PositiveIntegerField(default=0)
    note = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "website template"

    def __str__(self):
        return self.name

    def suits(self, group: str) -> bool:
        wanted = {g.strip().lower() for g in self.groups.split(",") if g.strip()}
        return "zote" in wanted or "all" in wanted or (group or "").lower() in wanted


class TemplateFile(models.Model):
    template = models.ForeignKey(SiteTemplate, related_name="files", on_delete=models.CASCADE)
    path = models.CharField(max_length=300)
    content = models.BinaryField()
    content_type = models.CharField(max_length=80, default="application/octet-stream")
    size = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = [("template", "path")]
        ordering = ["path"]

    def __str__(self):
        return self.path


class LeadSite(models.Model):
    """A lead's sample website, opened at /mfano/<id>/. Remaking it keeps the
    same id, so a link already in a draft keeps working."""

    class Source(models.TextChoices):
        BUILTIN = "builtin", "Ya msingi"
        TEMPLATE = "template", "Template"
        AI = "ai", "AI"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    lead = models.OneToOneField(Lead, related_name="site", on_delete=models.CASCADE)
    source = models.CharField(max_length=12, choices=Source.choices, default=Source.BUILTIN)
    template = models.ForeignKey(SiteTemplate, null=True, blank=True, related_name="sites",
                                 on_delete=models.SET_NULL)
    html = models.TextField(blank=True, default="")
    view_count = models.PositiveIntegerField(default=0)
    last_viewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "sample website"

    def __str__(self):
        return f"Sample site for {self.lead}"


class OvertureCandidate(models.Model):
    """A Tanzanian business from Overture Maps, waiting to go on the board."""

    overture_id = models.CharField(max_length=64, unique=True)
    name = models.CharField(max_length=255)
    group = models.CharField(max_length=20)
    category = models.CharField(max_length=80, blank=True, default="")
    phone = models.CharField(max_length=40, blank=True, default="")
    website = models.URLField(max_length=500, blank=True, default="")
    email = models.EmailField(blank=True, default="")
    city = models.CharField(max_length=120, blank=True, default="")
    address = models.CharField(max_length=255, blank=True, default="")
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    confidence = models.FloatField(default=0)
    has_mobile = models.BooleanField(default=False)
    release = models.CharField(max_length=40, blank=True, default="")
    promoted = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["promoted", "has_mobile", "confidence"])]

    def __str__(self):
        return self.name
