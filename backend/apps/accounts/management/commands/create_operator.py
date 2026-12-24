"""Create a PLATFORM STAFF account for the operator console.

The console now has TWO differentiated roles (see apps/control/permissions):

  superadmin — Platform Admin. Everything, including the .env dashboard,
               kill switches, system settings, operators management,
               impersonation and destructive actions.
  operator   — Support Operator. Users, organizations, bookings, audit,
               security events, reports, health and developer-platform
               moderation. NO env dashboard, settings, or destructive powers.

All staff (is_platform_admin=True):
  * /ctl/* on the separate console host ONLY
  * is_staff=False  -> NO access to the Django back-office admin
  * is_superuser=False
Staff must enrol TOTP before the console accepts their login (Security page
of the business app), so the command prints the next step.

Usage:
    python manage.py create_operator --email ops@example.com --name "Ops" [--role operator|superadmin]
"""
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Create a platform staff account (Operator Console only — no Django admin access)."

    def add_arguments(self, parser):
        parser.add_argument("--email", required=True)
        parser.add_argument("--name", default="")
        parser.add_argument("--password", default=None, help="Prompted when omitted.")
        parser.add_argument("--role", default="operator", choices=["operator", "superadmin"],
                            help="Console role: operator (support) or superadmin (platform admin).")

    def handle(self, *args, **opts):
        from getpass import getpass

        from apps.accounts.models import User

        email = opts["email"].strip().lower()
        role = opts["role"]
        if User.objects.filter(email=email).exists():
            raise CommandError(f"A user with email {email} already exists.")
        password = opts.get("password") or getpass("Operator password: ")
        if not password or len(password) < 10:
            raise CommandError("Password must be at least 10 characters.")
        from core.validators import ValidationError as PolicyError, validate_password as policy_check

        try:
            policy_check(password, email=email)
        except PolicyError as exc:
            raise CommandError(str(exc)) from exc
        user = User.objects.create_user(email=email, password=password, full_name=opts["name"])
        user.is_platform_admin = True
        user.is_staff = False           # strictly separated from the Django admin
        user.is_superuser = False
        user.operator_role = role
        user.email_verified = True
        user.save(update_fields=["is_platform_admin", "is_staff", "is_superuser",
                                 "operator_role", "email_verified"])
        self.stdout.write(self.style.SUCCESS(f"{role} created: {email}"))
        self.stdout.write("Next steps:")
        self.stdout.write("  1. Log into the business app, open Security and enrol TOTP (mandatory).")
        self.stdout.write("  2. Log into the Operator Console on its own host with email + password + TOTP.")
        self.stdout.write("  This account has NO Django admin access (is_staff=False).")
        if role == "operator":
            self.stdout.write("  Role: Support Operator — access to environment configuration, operator settings, and destructive actions is restricted.")
        else:
            self.stdout.write("  Role: Platform Admin — full console control.")
