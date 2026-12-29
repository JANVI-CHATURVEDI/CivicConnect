import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('reports', '0019_equity_snapshot'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='ChannelSession',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('channel', models.CharField(default='telegram', max_length=32)),
                ('external_id', models.CharField(max_length=64)),
                ('state', models.CharField(default='start', max_length=32)),
                ('draft', models.JSONField(blank=True, default=dict)),
                ('updated_at', models.DateTimeField(auto_now=True)),
            ],
            options={
                'indexes': [models.Index(fields=['channel', 'external_id'], name='reports_cha_channel_bf56c8_idx'), models.Index(fields=['state'], name='reports_cha_state_d25ece_idx'), models.Index(fields=['updated_at'], name='reports_cha_updated_2bf7b3_idx')],
                'constraints': [models.UniqueConstraint(fields=('channel', 'external_id'), name='unique_channel_session')],
            },
        ),
        migrations.CreateModel(
            name='ChannelLink',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('channel', models.CharField(default='telegram', max_length=32)),
                ('external_id', models.CharField(max_length=64)),
                ('linked_at', models.DateTimeField(auto_now_add=True)),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='telegram_links', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'indexes': [models.Index(fields=['external_id'], name='reports_cha_externa_f09a22_idx'), models.Index(fields=['user'], name='reports_cha_user_id_a24b3b_idx')],
                'constraints': [models.UniqueConstraint(fields=('user', 'channel', 'external_id'), name='unique_user_channel_external')],
            },
        ),
        migrations.CreateModel(
            name='ChannelLinkCode',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('code', models.CharField(max_length=8)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('expires_at', models.DateTimeField()),
                ('used', models.BooleanField(default=False)),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='telegram_link_codes', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'indexes': [models.Index(fields=['expires_at'], name='reports_cha_expires_be3b52_idx'), models.Index(fields=['used'], name='reports_cha_used_e7bbcb_idx')],
                'constraints': [models.UniqueConstraint(fields=('user', 'code'), name='unique_user_link_code')],
            },
        ),
    ]
