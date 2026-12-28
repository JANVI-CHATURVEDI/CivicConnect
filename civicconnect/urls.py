from django.conf import settings
from django.contrib import admin
from django.contrib.auth import views as av
from django.contrib.sitemaps import Sitemap
from django.contrib.sitemaps.views import sitemap as sitemap_view
from django.core.files.storage import default_storage
from django.http import FileResponse, Http404, HttpResponse
from django.urls import include, path, reverse

from reports.public import public_reports
from reports.uploads import is_public_media_path, media_allowed_for_user
from reports.views import RoleLoginView


class PublicReportSitemap(Sitemap):
    priority = 0.5
    changefreq = "daily"

    def items(self):
        return public_reports().only("id", "updated_at")

    def location(self, obj):
        return reverse("public_report_preview", args=[obj.id])

    def lastmod(self, obj):
        return obj.updated_at


sitemaps = {"reports": PublicReportSitemap}


def robots(_r):
    sitemap_url = f"{settings.SITE_URL}/sitemap.xml"
    return HttpResponse(
        "User-agent: *\nAllow: /transparency/\nDisallow: /dashboard/\nDisallow: /reports/\n"
        f"Sitemap: {sitemap_url}\n",
        content_type="text/plain",
    )


MEDIA_CONTENT_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}


def _safe_media_path(path):
    """Return a normalised relative image path, or an empty string if unsafe."""
    if not path or "\x00" in path or "\\" in path or path.startswith("/"):
        return ""
    parts = path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return ""
    suffix = "." + parts[-1].rsplit(".", 1)[-1].lower() if "." in parts[-1] else ""
    if suffix not in MEDIA_CONTENT_TYPES:
        return ""
    return "/".join(parts)


def serve_media(request, path):
    """Serve media with strict public-blur and report-scope rules.

    Anonymous visitors and unrelated citizens can only read ready blurred
    public photos of public reports. Originals, thumbnails and resolution
    photos require a signed-in owner or staff member in scope.
    """
    clean_path = _safe_media_path(path)
    if not clean_path:
        raise Http404("Media not found")
    if is_public_media_path(clean_path):
        cache_control = "public, max-age=300"
    else:
        if not media_allowed_for_user(request.user, clean_path):
            raise Http404("Media not found")
        cache_control = "private, no-store"
    if not default_storage.exists(clean_path):
        raise Http404("Media not found")
    suffix = "." + clean_path.rsplit(".", 1)[-1].lower()
    try:
        stored_file = default_storage.open(clean_path, "rb")
    except FileNotFoundError as exc:
        raise Http404("Media not found") from exc
    response_file = FileResponse(stored_file, content_type=MEDIA_CONTENT_TYPES[suffix])
    response_file["Cache-Control"] = cache_control
    response_file["X-Content-Type-Options"] = "nosniff"
    return response_file


urlpatterns = [
    path("admin/", admin.site.urls),
    path("login/", RoleLoginView.as_view(), name="login"),
    path("logout/", av.LogoutView.as_view(), name="logout"),
    path(
        "password-reset/",
        av.PasswordResetView.as_view(template_name="registration/password_reset_form.html"),
        name="password_reset",
    ),
    path(
        "password-reset/done/",
        av.PasswordResetDoneView.as_view(template_name="registration/password_reset_done.html"),
        name="password_reset_done",
    ),
    path(
        "password-reset/confirm/<uidb64>/<token>/",
        av.PasswordResetConfirmView.as_view(template_name="registration/password_reset_confirm.html"),
        name="password_reset_confirm",
    ),
    path(
        "password-reset/complete/",
        av.PasswordResetCompleteView.as_view(template_name="registration/password_reset_complete.html"),
        name="password_reset_complete",
    ),
    path("robots.txt", robots, name="robots"),
    path("sitemap.xml", sitemap_view, {"sitemaps": sitemaps}),
    path("", include("reports.urls")),
]
if settings.SERVE_MEDIA:
    urlpatterns += [path("media/<path:path>", serve_media, name="serve_media")]
