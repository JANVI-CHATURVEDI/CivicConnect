"""Response hardening headers not covered by Django's SecurityMiddleware."""

from django.conf import settings


class SecurityHeadersMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if "Content-Security-Policy" not in response:
            response["Content-Security-Policy"] = getattr(
                settings, "CONTENT_SECURITY_POLICY", "default-src 'self'"
            )
        if "Permissions-Policy" not in response:
            response["Permissions-Policy"] = (
                "camera=(), microphone=(), payment=(), usb=(), geolocation=(self)"
            )
        if "Cross-Origin-Opener-Policy" not in response:
            response["Cross-Origin-Opener-Policy"] = "same-origin"
        if "Referrer-Policy" not in response:
            response["Referrer-Policy"] = "same-origin"
        return response
