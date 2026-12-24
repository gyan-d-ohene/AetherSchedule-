import aether_shared.utils
import django.db.models.deletion
import uuid
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('orgs', '0003_ssoconfig'),
    ]

    operations = [
        migrations.AddField(
            model_name='organization',
            name='dev_plan',
            field=models.CharField(blank=True, default='', help_text='Developer platform tier override (free|power|scale|enterprise). Empty = derived from plan.', max_length=16),
        ),
        migrations.AddField(
            model_name='organization',
            name='quiet_hours',
            field=models.JSONField(blank=True, default=list, help_text='Org-level quiet hours policy agents must respect: [{"days":[0-6],"start":"22:00","end":"07:00","tz":"UTC"}]'),
        ),
    ]
