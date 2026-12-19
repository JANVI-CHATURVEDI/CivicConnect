from django.conf import settings
from django.contrib import admin
from django.contrib.auth import views as av
from django.contrib.sitemaps import Sitemap
from django.contrib.sitemaps.views import sitemap as sitemap_view
from django.http import Http404, HttpResponse
from django.urls import include, path, reverse
from django.views.static import serve as static_serve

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


def serve_media(request, path):
    """Controlled media serving used when no Nginx/S3 layer is configured.

    Public report thumbnails are readable anonymously; all other report
    uploads require a signed-in user who can view that report.
    """
    allowed_path = path
    if is_public_media_path(path):
        response_file = static_serve(request, allowed_path, document_root=settings.MEDIA_ROOT)
        response_file["Cache-Control"] = "public, max-age=300"
        return response_file
    if not media_allowed_for_user(request.user, path):
        raise Http404("Media not found")
    response_file = static_serve(request, allowed_path, document_root=settings.MEDIA_ROOT)
    response_file["Cache-Control"] = "private, no-store"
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
        av.PasswordResetCompleteView.as_view(
            template_name="registration/password_reset_complete.html"
        ),
        name="password_reset_complete",
    ),
    path("robots.txt", robots, name="robots"),
    path("sitemap.xml", sitemap_view, {"sitemaps": sitemaps}),
    path("", include("reports.urls")),
]
if settings.SERVE_MEDIA:
    urlpatterns += [path("media/<path:path>", serve_media, name="serve_media")]
