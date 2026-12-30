from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('reports', '0023_manual_routing'),
    ]

    operations = [
        migrations.AddField(
            model_name='report',
            name='photo_check_note',
            field=models.CharField(blank=True, max_length=255),
        ),
        migrations.AddField(
            model_name='report',
            name='photo_check_status',
            field=models.CharField(blank=True, choices=[('pending', 'Photo check pending'), ('checked', 'Photo checked'), ('rejected', 'Photo rejected')], db_index=True, max_length=10),
        ),
    ]
