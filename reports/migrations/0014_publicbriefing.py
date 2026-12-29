from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('reports', '0013_copilotdraft'),
    ]

    operations = [
        migrations.CreateModel(
            name='PublicBriefing',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('week_start', models.DateField(unique=True)),
                ('text', models.TextField()),
                ('numbers', models.JSONField(blank=True, default=dict)),
                ('source', models.CharField(choices=[('gemini', 'Language model'), ('template', 'Template')], default='template', max_length=10)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
            ],
            options={
                'ordering': ['-week_start'],
            },
        ),
    ]
