"""Mini REST API (DRF). Shares the web app's validation and triage rules."""

from django.conf import settings
from django.db import transaction
from rest_framework import permissions, serializers, viewsets
from rest_framework import views as drf_views
from rest_framework.response import Response

from . import permissions as perm
from .ai.service import analyze_report_full, content_hash
from .lifecycle import sla_due_for
from .models import AIAnalysis, Report, StatusEvent
from .roles import get_profile


class ReportSerializer(serializers.ModelSerializer):
    title = serializers.CharField(min_length=4, max_length=160)
    description = serializers.CharField(max_length=4000, trim_whitespace=True)
    latitude = serializers.DecimalField(max_digits=10, decimal_places=7, required=False, allow_null=True)
    longitude = serializers.DecimalField(max_digits=10, decimal_places=7, required=False, allow_null=True)

    class Meta:
        model = Report
        fields = [
            "id",
            "title",
            "description",
            "category",
            "priority",
            "priority_score",
            "status",
            "department",
            "state",
            "latitude",
            "longitude",
            "created_at",
        ]
        read_only_fields = ["priority", "priority_score", "status", "department", "created_at"]

    def validate(self, attrs):
        latitude = attrs.get("latitude")
        longitude = attrs.get("longitude")
        if (latitude is None) != (longitude is None):
            raise serializers.ValidationError("Provide both latitude and longitude, or neither.")
        if latitude is not None and not (-90 <= float(latitude) <= 90):
            raise serializers.ValidationError({"latitude": "Latitude is out of range."})
        if longitude is not None and not (-180 <= float(longitude) <= 180):
            raise serializers.ValidationError({"longitude": "Longitude is out of range."})
        if attrs.get("category") == "other" and not attrs.get("description", "").strip():
            raise serializers.ValidationError({"description": "Describe an 'other' issue."})
        return attrs


class ReportViewSet(viewsets.ModelViewSet):
    serializer_class = ReportSerializer
    permission_classes = [permissions.IsAuthenticated]
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        profile = get_profile(self.request.user)
        if profile.role in ("admin", "superadmin", "officer"):
            return perm.staff_scope(profile).order_by("-created_at")
        return Report.objects.filter(citizen=self.request.user).order_by("-created_at")

    def perform_create(self, serializer):
        data = serializer.validated_data
        analysis = analyze_report_full(
            title=data.get("title", ""),
            description=data.get("description", ""),
            category=data.get("category", ""),
            latitude=data.get("latitude"),
            longitude=data.get("longitude"),
        )
        with transaction.atomic():
            report = serializer.save(
                citizen=self.request.user,
                department=analysis["department"],
                priority=analysis["suggested_priority"],
                priority_score=int(analysis["priority_score"]),
                priority_reasons=analysis["priority_reasons"],
                ai_priority_suggested=analysis["suggested_priority"],
                ai_source=analysis["ai_source"],
                action_brief=analysis.get("action_brief", ""),
                needs_review=analysis["flag"] != "ok",
                flag_reason=analysis["flag"] if analysis["flag"] != "ok" else "",
                duplicate_of_id=analysis["duplicates"][0]["id"] if analysis["duplicates"] else None,
                sla_due=sla_due_for(analysis["suggested_priority"]),
            )
            AIAnalysis.objects.create(
                report=report,
                content_hash=content_hash(
                    report.title, report.description, report.category, report.latitude, report.longitude
                ),
                source=analysis["ai_source"],
                model=analysis.get("model") or (
                    settings.GEMINI_MODEL if analysis["ai_source"] == "gemini" else "rule-engine"
                ),
                latency_ms=analysis.get("latency_ms", 0),
                confidence=analysis.get("confidence", 0.0),
                payload=analysis,
            )
            StatusEvent.objects.create(
                report=report,
                old_status="",
                new_status="reported",
                actor=self.request.user,
                note="Report submitted via API",
            )


class StatsView(drf_views.APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        public_qs = Report.objects.exclude(needs_review=True).exclude(flag_reason="spam")
        total = public_qs.count()
        resolved = public_qs.filter(status__in=("resolved", "confirmed")).count()
        return Response({"total": total, "resolved": resolved})
