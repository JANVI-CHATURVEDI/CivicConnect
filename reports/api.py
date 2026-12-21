"""Mini REST API (DRF). Shares the web app's validation and triage rules."""

from rest_framework import permissions, serializers, viewsets
from rest_framework import views as drf_views
from rest_framework.response import Response

from . import permissions as perm
from . import public
from .ai.service import analyze_report_full
from .constants import STATES
from .models import Report
from .roles import get_profile
from .services import apply_analysis, persist_new_report


class ReportSerializer(serializers.ModelSerializer):
    title = serializers.CharField(min_length=4, max_length=160)
    description = serializers.CharField(max_length=4000, trim_whitespace=True)
    state = serializers.ChoiceField(
        choices=[code for code, _label in STATES], required=True, allow_blank=False
    )
    latitude = serializers.DecimalField(
        max_digits=10, decimal_places=7, required=True, allow_null=False
    )
    longitude = serializers.DecimalField(
        max_digits=10, decimal_places=7, required=True, allow_null=False
    )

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
        if latitude is None or longitude is None:
            raise serializers.ValidationError(
                "A valid location (latitude and longitude) is required."
            )
        if not (-90 <= float(latitude) <= 90):
            raise serializers.ValidationError({"latitude": "Latitude is out of range."})
        if not (-180 <= float(longitude) <= 180):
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
        report = Report(citizen=self.request.user, **data)
        apply_analysis(report, analysis)
        persist_new_report(
            report,
            actor=self.request.user,
            analysis=analysis,
            note="Report submitted via API",
            award_points=True,
        )
        serializer.instance = report


class StatsView(drf_views.APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        public_qs = public.public_reports()
        total = public_qs.count()
        resolved = public_qs.filter(status__in=("resolved", "confirmed")).count()
        return Response({"total": total, "resolved": resolved})
