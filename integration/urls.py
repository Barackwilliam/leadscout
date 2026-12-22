"""
Wire into jamiitek's root urls.py:

    path("tools/", include("tools.urls")),

Public:  /tools/scan/
Staff:   /tools/leads/
"""
from django.urls import path

from . import views

urlpatterns = [
    path("scan/", views.scan_page, name="ls-scan"),
    path("scan/run/", views.scan_run, name="ls-scan-run"),
    path("leads/", views.dashboard, name="ls-dashboard"),
    path("leads/<uuid:lead_id>/", views.lead_detail, name="ls-lead"),
]
