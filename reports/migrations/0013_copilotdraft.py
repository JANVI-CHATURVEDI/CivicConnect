import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('reports', '0012_resolution_verification'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='CopilotDraft',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('kind', models.CharField(choices=[('summary', 'Thread summary'), ('reply', 'Citizen reply'), ('resolution_note', 'Resolution note')], max_length=20)),
                ('text', models.TextField()),
                ('source', models.CharField(choices=[('gemini', 'Language model'), ('template', 'Template')], default='template', max_length=10)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('used', models.BooleanField(default=False)),
                ('created_by', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='copilot_drafts', to=settings.AUTH_USER_MODEL)),
                ('report', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='copilot_drafts', to='reports.report')),
            ],
            options={
                'ordering': ['-created_at', '-id'],
                'indexes': [models.Index(fields=['report', 'kind', '-created_at'], name='reports_cop_report__3dd07e_idx'), models.Index(fields=['created_by', '-created_at'], name='reports_cop_created_94ea1d_idx')],
            },
        ),
    ]
