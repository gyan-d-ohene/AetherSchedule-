# Refresh-rotation reuse detection on OAuthAccessToken (RFC 6819 §5.2.2.2):
# previous_token_hash links a token row to the refresh token it replaced and
# rotated marks the row's refresh token as single-use.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('devplatform', '0003_alter_oauthaccesstoken_token_type'),
    ]

    operations = [
        migrations.AddField(
            model_name='oauthaccesstoken',
            name='previous_token_hash',
            field=models.CharField(blank=True, db_index=True, default='', help_text='refresh_hash of the token row this one replaced.', max_length=64),
        ),
        migrations.AddField(
            model_name='oauthaccesstoken',
            name='rotated',
            field=models.BooleanField(default=False, help_text="True once this row's refresh token has been exchanged (single use)."),
        ),
    ]
