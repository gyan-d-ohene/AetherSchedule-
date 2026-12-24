from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("orgs", "0005_org_security_policies"),
    ]

    operations = [
        migrations.AlterField(
            model_name="organization",
            name="plan",
            field=models.CharField(
                choices=[
                    ("standard", "Standard"),
                    ("free", "Legacy identifier"),
                    ("pro", "Legacy identifier"),
                    ("business", "Legacy identifier"),
                    ("enterprise", "Legacy identifier"),
                ],
                default="standard",
                max_length=16,
            ),
        ),
    ]
