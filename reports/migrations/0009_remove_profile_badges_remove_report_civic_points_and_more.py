from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('reports', '0008_aianalysis_reports_aia_report__ae8f1c_idx_and_more'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='profile',
            name='badges',
        ),
        migrations.RemoveField(
            model_name='report',
            name='civic_points',
        ),
        migrations.RemoveField(
            model_name='report',
            name='display_name_public',
        ),
    ]
