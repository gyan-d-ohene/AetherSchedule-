"""v3.0: server-truth timezone source tracking for per-user midnight rotation."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0003_alter_authtoken_purpose"),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="tz_source",
            field=models.CharField(default="profile", max_length=32,
                                   help_text="How timezone was resolved server-side: "
                                             "profile | ip_geo | org | utc | hint_pending_verification"),
        ),
    ]
