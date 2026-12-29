from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('reports', '0004_state_and_profile'),
    ]

    operations = [
        migrations.AddField(
            model_name='report',
            name='flag_reason',
            field=models.CharField(blank=True, max_length=120),
        ),
        migrations.AddField(
            model_name='report',
            name='needs_review',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='report',
            name='resolved_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
