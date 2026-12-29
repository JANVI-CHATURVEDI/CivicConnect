import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('reports', '0015_prediction_and_hotspots'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='profile',
            name='phone',
            field=models.CharField(blank=True, max_length=20),
        ),
        migrations.AddField(
            model_name='profile',
            name='sms_opt_in',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='report',
            name='safety_ack_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='report',
            name='safety_ack_by',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='safety_ack_reports', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='report',
            name='safety_critical',
            field=models.BooleanField(db_index=True, default=False),
        ),
        migrations.AddField(
            model_name='report',
            name='safety_escalated_again_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='report',
            name='safety_escalated_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='report',
            name='safety_type',
            field=models.CharField(blank=True, choices=[('open_manhole', 'Open manhole'), ('exposed_wire', 'Exposed live wire'), ('gas_leak', 'Gas leak'), ('fallen_tree', 'Fallen tree'), ('deep_flooding', 'Deep flooding'), ('structural_risk', 'Structural collapse risk'), ('sinkhole', 'Sinkhole')], max_length=24),
        ),
        migrations.AddIndex(
            model_name='report',
            index=models.Index(fields=['safety_critical', 'safety_ack_at'], name='reports_rep_safety__d07bed_idx'),
        ),
    ]
