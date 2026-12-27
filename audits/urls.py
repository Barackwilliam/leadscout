from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import admin_api, pipeline_api, site_views, templates_api, views, web_views

router = DefaultRouter()
router.register("leads", views.LeadViewSet, basename="lead")
router.register("audits", views.AuditViewSet, basename="audit")
router.register("contacts", views.ContactViewSet, basename="contact")
router.register("outreach", views.OutreachViewSet, basename="outreach")

urlpatterns = [
    # Public
    path("", web_views.home, name="scan-page"),
    path("scan/run/", web_views.scan, name="web-scan"),
    path("scan/unlock/", web_views.unlock, name="web-unlock"),
    path("scan/evidence/<uuid:audit_id>/", web_views.evidence_status, name="web-evidence"),
    path("scan/evidence/<uuid:audit_id>/photo", web_views.evidence_photo, name="web-evidence-photo"),
    path("api/scan/", views.public_scan, name="public-scan"),
    path("p/<slug:slug>/", views.preview_page, name="preview"),

    # Read-only admin data for JamiiTek Manage (X-Admin-Key header)
    path("api/admin/summary/", admin_api.admin_summary, name="admin-summary"),
    # Lead pipeline for JamiiTek Manage (same key; see pipeline_api.py)
    path("api/admin/pipeline/", pipeline_api.pipeline_overview, name="admin-pipeline"),
    path("api/admin/pipeline/run/", pipeline_api.pipeline_run, name="admin-pipeline-run"),
    path("api/admin/leads/<uuid:lead_id>/", pipeline_api.lead_report, name="admin-lead"),
    path("api/admin/leads/<uuid:lead_id>/action/", pipeline_api.lead_action,
         name="admin-lead-action"),
    path("api/admin/leads/<uuid:lead_id>/site/", templates_api.lead_site_upload,
         name="admin-lead-site"),
    path("api/admin/templates/", templates_api.templates, name="admin-templates"),
    path("api/admin/templates/<uuid:template_id>/", templates_api.template_change,
         name="admin-template"),
    path("api/admin/templates/<uuid:template_id>/delete/", templates_api.template_delete,
         name="admin-template-delete"),
    path("pitch/<uuid:poster_id>.jpg", pipeline_api.pitch_poster, name="pitch-poster"),
    # Sample websites for leads (public, unguessable id) and template previews (staff)
    path("mfano/<uuid:site_id>/", site_views.site_page, name="lead-site"),
    path("mfano/<uuid:site_id>/<path:asset>", site_views.site_page, name="lead-site-asset"),
    path("kiolezo/<uuid:template_id>/", site_views.template_sample, name="template-sample"),
    path("kiolezo/<uuid:template_id>/<path:asset>", site_views.template_sample,
         name="template-sample-asset"),

    # Internal - this is what JamiiTek's dashboard will consume
    path("api/", include(router.urls)),
]
