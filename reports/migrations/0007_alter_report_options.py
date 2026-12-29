from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('reports', '0006_aianalysis_notification_statusevent_and_more'),
    ]

    operations = [
        migrations.AlterModelOptions(
            name='report',
            options={'ordering': ['-created_at']},
        ),
    ]
