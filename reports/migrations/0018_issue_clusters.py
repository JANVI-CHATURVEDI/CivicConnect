import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('reports', '0017_comment_body_original_comment_body_translated_and_more'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='IssueCluster',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('title', models.CharField(max_length=160)),
                ('summary', models.TextField(blank=True)),
                ('category', models.CharField(choices=[('road', 'Road Damage'), ('water', 'Water Leakage'), ('garbage', 'Garbage Overflow'), ('light', 'Broken Streetlight'), ('tree', 'Fallen Tree'), ('manhole', 'Open Manhole'), ('traffic', 'Traffic Signal'), ('other', 'Other Hazard')], max_length=20)),
                ('state', models.CharField(blank=True, choices=[('KA', 'Karnataka'), ('AP', 'Andhra Pradesh'), ('KL', 'Kerala'), ('TN', 'Tamil Nadu'), ('MH', 'Maharashtra'), ('UP', 'Uttar Pradesh'), ('GA', 'Goa'), ('GJ', 'Gujarat'), ('RJ', 'Rajasthan'), ('HP', 'Himachal Pradesh'), ('TG', 'Telangana'), ('AR', 'Arunachal Pradesh'), ('AS', 'Assam'), ('BR', 'Bihar'), ('CT', 'Chhattisgarh'), ('HR', 'Haryana'), ('JH', 'Jharkhand'), ('MP', 'Madhya Pradesh'), ('MN', 'Manipur'), ('ML', 'Meghalaya'), ('MZ', 'Mizoram'), ('NL', 'Nagaland'), ('OR', 'Odisha'), ('PB', 'Punjab'), ('SK', 'Sikkim'), ('TR', 'Tripura'), ('UT', 'Uttarakhand'), ('WB', 'West Bengal'), ('AN', 'Andaman and Nicobar Islands'), ('CH', 'Chandigarh'), ('DH', 'Dadra and Nagar Haveli and Daman and Diu'), ('DL', 'Delhi'), ('JK', 'Jammu and Kashmir'), ('LD', 'Lakshadweep'), ('LA', 'Ladakh'), ('PY', 'Puducherry')], max_length=30)),
                ('centre_lat', models.DecimalField(blank=True, decimal_places=7, max_digits=10, null=True)),
                ('centre_lng', models.DecimalField(blank=True, decimal_places=7, max_digits=10, null=True)),
                ('status', models.CharField(choices=[('open', 'Open'), ('closed', 'Closed')], default='open', max_length=10)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('confirmed_at', models.DateTimeField(blank=True, null=True)),
                ('confirmed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='confirmed_clusters', to=settings.AUTH_USER_MODEL)),
                ('primary_report', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='primary_for_clusters', to='reports.report')),
            ],
            options={
                'ordering': ['-created_at', '-id'],
            },
        ),
        migrations.CreateModel(
            name='ClusterSuggestion',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('score', models.FloatField(default=0.0)),
                ('status', models.CharField(choices=[('pending', 'Pending'), ('accepted', 'Accepted'), ('rejected', 'Rejected')], default='pending', max_length=10)),
                ('decided_at', models.DateTimeField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('decided_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='decided_cluster_suggestions', to=settings.AUTH_USER_MODEL)),
                ('report', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='cluster_suggestions', to='reports.report')),
                ('cluster', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='suggestions', to='reports.issuecluster')),
            ],
            options={
                'ordering': ['-created_at', '-id'],
            },
        ),
        migrations.AddField(
            model_name='report',
            name='cluster',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='reports', to='reports.issuecluster'),
        ),
        migrations.AddIndex(
            model_name='issuecluster',
            index=models.Index(fields=['status'], name='reports_iss_status_2ef549_idx'),
        ),
        migrations.AddIndex(
            model_name='issuecluster',
            index=models.Index(fields=['state', 'category'], name='reports_iss_state_cb35a0_idx'),
        ),
        migrations.AddIndex(
            model_name='clustersuggestion',
            index=models.Index(fields=['status'], name='reports_clu_status_a36eca_idx'),
        ),
        migrations.AddIndex(
            model_name='clustersuggestion',
            index=models.Index(fields=['report'], name='reports_clu_report__a501be_idx'),
        ),
        migrations.AddIndex(
            model_name='clustersuggestion',
            index=models.Index(fields=['cluster', 'status'], name='reports_clu_cluster_e49f37_idx'),
        ),
        migrations.AddConstraint(
            model_name='clustersuggestion',
            constraint=models.UniqueConstraint(fields=('report', 'cluster'), name='unique_cluster_suggestion'),
        ),
    ]
