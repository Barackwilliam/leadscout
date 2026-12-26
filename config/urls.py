from django.contrib import admin
from django.urls import include, path

from audits import manage_sso

urlpatterns = [
    # /admin/login/ goes straight to the Manage sign-in form (?akiba=1 = local form).
    path("admin/login/", manage_sso.admin_login, name="admin-login-sso"),
    path("admin/", admin.site.urls),
    # Kuingia admin kwa akaunti ya JamiiTek Manage (audits/manage_sso.py)
    path("sso/manage/", manage_sso.start, name="manage-sso"),
    path("sso/manage/callback/", manage_sso.callback, name="manage-sso-callback"),
    path("", include("audits.urls")),
]
