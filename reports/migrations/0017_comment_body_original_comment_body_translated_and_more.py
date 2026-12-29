from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('reports', '0016_profile_phone_profile_sms_opt_in_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='comment',
            name='body_original',
            field=models.TextField(blank=True, default=''),
        ),
        migrations.AddField(
            model_name='comment',
            name='body_translated',
            field=models.TextField(blank=True, default=''),
        ),
        migrations.AddField(
            model_name='comment',
            name='body_translated_lang',
            field=models.CharField(blank=True, default='', max_length=5),
        ),
        migrations.AddField(
            model_name='profile',
            name='preferred_language',
            field=models.CharField(choices=[('en', 'English'), ('hi', 'Hindi'), ('bn', 'Bengali'), ('ta', 'Tamil'), ('te', 'Telugu'), ('mr', 'Marathi'), ('gu', 'Gujarati'), ('kn', 'Kannada'), ('pa', 'Punjabi'), ('ml', 'Malayalam'), ('ur', 'Urdu')], default='en', max_length=5),
        ),
        migrations.CreateModel(
            name='TextTranslation',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('content_hash', models.CharField(max_length=64)),
                ('source_lang', models.CharField(max_length=5)),
                ('target_lang', models.CharField(max_length=5)),
                ('text', models.TextField()),
                ('source', models.CharField(default='gemini', max_length=10)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
            ],
            options={
                'indexes': [models.Index(fields=['source_lang', 'target_lang'], name='reports_tex_source__e4be31_idx')],
                'constraints': [models.UniqueConstraint(fields=('content_hash', 'source_lang', 'target_lang'), name='unique_text_translation')],
            },
        ),
    ]
