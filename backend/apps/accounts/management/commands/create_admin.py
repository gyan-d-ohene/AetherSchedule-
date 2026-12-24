"""Create a PLATFORM ADMINISTRATOR account (V5).

Since V5 the platform administrator panel IS the Django admin
(`apps.control.admin_site` at `/<DJANGO_ADMIN_URL>/`). The created account has:

  * is_staff=True / is_superuser=True  -> full admin site access
  * is_platform_admin=True             -> platform administration is allowed
  * operator_role=superadmin           -> every operator scope (config, security,
                                          operators management, impersonation, …)

For a restricted support operator, create the account here then use
Administrator panel -> Operators to switch the role to `operator`.

Usage:
    python manage.py create_admin --email admin@example.com --name "Admin"
"""
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Create a platform administrator for the Django administrator panel."

    def add_arguments(self, parser):
        parser.add_argument("--email", required=True)
        parser.add_argument("--name", default="")
        parser.add_argument("--password", default=None, help="Prompted when omitted.")
        parser.add_argument(
            "--role", default="superadmin", choices=["superadmin", "operator"],
            help="Platform role (default superadmin).")

    def handle(self, *args, **opts):
        from getpass import getpass

        from apps.accounts.models import User

        email = opts["email"].strip().lower()
        if User.objects.filter(email=email).exists():
            raise CommandError(f"A user with email {email} already exists.")
        password = opts.get("password") or getpass("Admin password: ")
        if not password or len(password) < 10:
            raise CommandError("Password must be at least 10 characters.")
        from core.validators import ValidationError as PolicyError, validate_password as policy_check

        try:
            policy_check(password, email=email)
        except PolicyError as exc:
            raise CommandError(str(exc)) from exc
        user = User.objects.create_user(email=email, password=password, full_name=opts["name"])
        user.is_staff = True
        user.is_superuser = True
        user.is_platform_admin = True
        user.operator_role = opts["role"]
        user.email_verified = True
        user.save(update_fields=["is_staff", "is_superuser", "is_platform_admin",
                                 "operator_role", "email_verified"])
        self.stdout.write(self.style.SUCCESS(f"Platform administrator created: {email} ({opts['role']})"))
        self.stdout.write("They can sign in at /<DJANGO_ADMIN_URL>/ — move DJANGO_ADMIN_URL off the "
                          "default in production and set ADMIN_IP_ALLOWLIST.")
