from django.db import migrations, models
from django.db.models import Q


def require_report_coordinates(apps, schema_editor):
    Report = apps.get_model("reports", "Report")
    missing = list(
        Report.objects.filter(Q(latitude__isnull=True) | Q(longitude__isnull=True)).values_list(
            "pk", flat=True
        )[:20]
    )
    if missing:
        raise RuntimeError(
            "Cannot require report coordinates while reports still lack latitude/longitude: "
            f"{missing}. Fill them before applying this migration."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("reports", "0021_reportphoto"),
    ]

    operations = [
        migrations.RunPython(require_report_coordinates, migrations.RunPython.noop),
        migrations.RemoveConstraint(
            model_name="report",
            name="report_latitude_range",
        ),
        migrations.RemoveConstraint(
            model_name="report",
            name="report_longitude_range",
        ),
        migrations.AlterField(
            model_name="report",
            name="latitude",
            field=models.DecimalField(decimal_places=7, max_digits=10),
        ),
        migrations.AlterField(
            model_name="report",
            name="longitude",
            field=models.DecimalField(decimal_places=7, max_digits=10),
        ),
        migrations.AddConstraint(
            model_name="report",
            constraint=models.CheckConstraint(
                condition=models.Q(("latitude__gte", -90), ("latitude__lte", 90)),
                name="report_latitude_range",
            ),
        ),
        migrations.AddConstraint(
            model_name="report",
            constraint=models.CheckConstraint(
                condition=models.Q(("longitude__gte", -180), ("longitude__lte", 180)),
                name="report_longitude_range",
            ),
        ),
    ]
