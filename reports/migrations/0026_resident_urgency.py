from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('reports', '0025_submission_key'),
    ]

    operations = [
        migrations.AddField(
            model_name='report',
            name='resident_urgency',
            field=models.CharField(blank=True, choices=[('low', 'Low'), ('medium', 'Medium'), ('high', 'High'), ('critical', 'Critical')], max_length=10),
        ),
    ]
