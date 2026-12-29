from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('reports', '0007_alter_report_options'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddIndex(
            model_name='aianalysis',
            index=models.Index(fields=['report', 'created_at'], name='reports_aia_report__ae8f1c_idx'),
        ),
        migrations.AddIndex(
            model_name='notification',
            index=models.Index(fields=['user', 'read'], name='reports_not_user_id_8a78bc_idx'),
        ),
        migrations.AddIndex(
            model_name='report',
            index=models.Index(fields=['state', 'status', 'created_at'], name='reports_rep_state_746422_idx'),
        ),
        migrations.AddIndex(
            model_name='report',
            index=models.Index(fields=['category', 'status', 'created_at'], name='reports_rep_categor_424d46_idx'),
        ),
        migrations.AddIndex(
            model_name='report',
            index=models.Index(fields=['status', 'sla_due'], name='reports_rep_status_b9c142_idx'),
        ),
        migrations.AddIndex(
            model_name='report',
            index=models.Index(fields=['needs_review'], name='reports_rep_needs_r_71481a_idx'),
        ),
        migrations.AddConstraint(
            model_name='report',
            constraint=models.CheckConstraint(condition=models.Q(('priority_score__gte', 0), ('priority_score__lte', 100)), name='report_priority_score_range'),
        ),
        migrations.AddConstraint(
            model_name='report',
            constraint=models.CheckConstraint(condition=models.Q(('rating__isnull', True), models.Q(('rating__gte', 1), ('rating__lte', 5)), _connector='OR'), name='report_rating_range'),
        ),
        migrations.AddConstraint(
            model_name='report',
            constraint=models.CheckConstraint(condition=models.Q(('latitude__isnull', True), models.Q(('latitude__gte', -90), ('latitude__lte', 90)), _connector='OR'), name='report_latitude_range'),
        ),
        migrations.AddConstraint(
            model_name='report',
            constraint=models.CheckConstraint(condition=models.Q(('longitude__isnull', True), models.Q(('longitude__gte', -180), ('longitude__lte', 180)), _connector='OR'), name='report_longitude_range'),
        ),
    ]
