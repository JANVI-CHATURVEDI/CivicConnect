from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('reports', '0022_report_coordinates_required'),
    ]

    operations = [
        migrations.AddField(
            model_name='report',
            name='routing_issue',
            field=models.CharField(blank=True, choices=[('mismatch', 'Pin and selected state differ'), ('unclear', 'State could not be verified'), ('unsupported', 'Pin is outside a supported jurisdiction')], db_index=True, max_length=16),
        ),
    ]
