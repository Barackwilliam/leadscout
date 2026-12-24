from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import admin_api, views

router = DefaultRouter()
router.register("leads", views.LeadViewSet, basename="lead")
router.register("audits", views.AuditViewSet, basename="audit")
router.register("contacts", views.ContactViewSet, basename="contact")
router.register("outreach", views.OutreachViewSet, basename="outreach")

urlpatterns = [
    # Public
    path("", views.scan_page, name="scan-page"),
    path("api/scan/", views.public_scan, name="public-scan"),
    path("p/<slug:slug>/", views.preview_page, name="preview"),

    # Read-only admin data for JamiiTek Manage (X-Admin-Key header)
    path("api/admin/summary/", admin_api.admin_summary, name="admin-summary"),

    # Internal - this is what JamiiTek's dashboard will consume
    path("api/", include(router.urls)),
]
