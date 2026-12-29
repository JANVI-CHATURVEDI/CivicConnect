from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('reports', '0010_aijob'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='report',
            name='blur_count',
            field=models.PositiveSmallIntegerField(default=0),
        ),
        migrations.AddField(
            model_name='report',
            name='public_image',
            field=models.ImageField(blank=True, null=True, upload_to='public/'),
        ),
        migrations.AddField(
            model_name='report',
            name='public_image_status',
            field=models.CharField(choices=[('pending', 'Pending'), ('ready', 'Ready'), ('withheld', 'Withheld')], default='pending', max_length=10),
        ),
        migrations.AddIndex(
            model_name='report',
            index=models.Index(fields=['public_image_status'], name='reports_rep_public__95aff9_idx'),
        ),
    ]
