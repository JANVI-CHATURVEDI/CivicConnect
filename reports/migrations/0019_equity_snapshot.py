import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('reports', '0018_issue_clusters'),
    ]

    operations = [
        migrations.CreateModel(
            name='EquitySnapshot',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('computed_at', models.DateTimeField(default=django.utils.timezone.now)),
                ('scope', models.CharField(choices=[('state', 'State'), ('cell', 'Grid cell')], max_length=10)),
                ('key', models.CharField(max_length=64)),
                ('n_reports', models.PositiveIntegerField()),
                ('ratio', models.FloatField()),
                ('ci_low', models.FloatField(blank=True, null=True)),
                ('ci_high', models.FloatField(blank=True, null=True)),
                ('label', models.CharField(choices=[('faster', 'Faster than typical'), ('no_clear', 'No clear difference'), ('slower', 'Slower than typical')], max_length=10)),
            ],
            options={
                'ordering': ['-computed_at', 'scope', 'key'],
                'indexes': [models.Index(fields=['computed_at'], name='reports_equ_compute_681ad3_idx'), models.Index(fields=['scope', 'key'], name='reports_equ_scope_664b55_idx')],
            },
        ),
    ]
