from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('reports', '0014_publicbriefing'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='HotspotSnapshot',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('month', models.DateField()),
                ('cell_lat', models.DecimalField(decimal_places=2, max_digits=6)),
                ('cell_lng', models.DecimalField(decimal_places=2, max_digits=6)),
                ('count', models.PositiveIntegerField()),
                ('created_at', models.DateTimeField(auto_now_add=True)),
            ],
            options={
                'ordering': ['-count', 'month', 'cell_lat', 'cell_lng'],
            },
        ),
        migrations.AddField(
            model_name='report',
            name='risk_notified_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddIndex(
            model_name='report',
            index=models.Index(fields=['risk_notified_at'], name='reports_rep_risk_no_55d929_idx'),
        ),
        migrations.AddIndex(
            model_name='hotspotsnapshot',
            index=models.Index(fields=['month'], name='reports_hot_month_ecb0d4_idx'),
        ),
        migrations.AddIndex(
            model_name='hotspotsnapshot',
            index=models.Index(fields=['-count'], name='reports_hot_count_3a4abc_idx'),
        ),
    ]
