from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('reports', '0026_resident_urgency'),
    ]

    operations = [
        migrations.AddField(
            model_name='report',
            name='unassigned_escalated_sla',
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
    ]
