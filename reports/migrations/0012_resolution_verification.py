import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('reports', '0011_report_blur_count_report_public_image_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='report',
            name='resolution_lat',
            field=models.DecimalField(blank=True, decimal_places=7, max_digits=10, null=True),
        ),
        migrations.AddField(
            model_name='report',
            name='resolution_lng',
            field=models.DecimalField(blank=True, decimal_places=7, max_digits=10, null=True),
        ),
        migrations.CreateModel(
            name='ResolutionCheck',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('verdict', models.CharField(choices=[('verified', 'Verified'), ('suspicious', 'Suspicious'), ('inconclusive', 'Inconclusive'), ('not_run', 'Not run')], default='not_run', max_length=12)),
                ('confidence', models.FloatField(default=0.0)),
                ('same_place', models.BooleanField(blank=True, null=True)),
                ('problem_fixed', models.BooleanField(blank=True, null=True)),
                ('gps_distance_m', models.FloatField(blank=True, null=True)),
                ('reasons', models.JSONField(blank=True, default=list)),
                ('remaining_hazards', models.TextField(blank=True)),
                ('source', models.CharField(choices=[('gemini', 'Language model + rules'), ('rules', 'Rules fallback')], default='rules', max_length=10)),
                ('model', models.CharField(blank=True, max_length=80)),
                ('latency_ms', models.PositiveIntegerField(default=0)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('report', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='resolution_checks', to='reports.report')),
            ],
            options={
                'ordering': ['-created_at', '-id'],
                'indexes': [models.Index(fields=['report', '-created_at'], name='reports_res_report__f50cae_idx')],
                'constraints': [models.CheckConstraint(condition=models.Q(('confidence__gte', 0.0), ('confidence__lte', 1.0)), name='resolution_confidence_range'), models.CheckConstraint(condition=models.Q(('gps_distance_m__isnull', True), ('gps_distance_m__gte', 0), _connector='OR'), name='resolution_gps_distance_nonnegative')],
            },
        ),
    ]
