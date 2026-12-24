"""Seed ONLY non-user data: notification templates, system settings defaults,
legal pages, feature flags, CMS placeholders, system roles.

No sample users, no sample organizations, no sample bookings — ever.
Idempotent: safe to run on every boot (SEED_ON_BOOT=1).
"""
from __future__ import annotations

from django.core.management.base import BaseCommand

from aether_shared.constants import ROLE_PERMISSIONS, SETTING_KEYS

from apps.orgs.models import Role
from apps.platform.models import CmsTestimonial, FeatureFlag, LegalPage, NotificationTemplate, PricingPlan, SystemSetting  # PricingPlan kept only to deactivate legacy rows


class Command(BaseCommand):
    help = "Seed non-user data (templates, settings, legal, flags, roles)."

    def handle(self, *args, **opts):
        created = 0

        # --- system settings -------------------------------------------------
        for key, value in SETTING_KEYS.items():
            obj, was_created = SystemSetting.objects.get_or_create(key=key, defaults={"value": value})
            created += int(was_created)
        self.stdout.write(f"system_settings: {len(SETTING_KEYS)} ensured")

        # --- notification templates (en + zh-hans baseline) -------------------
        templates = [
            ("verify_email", "en", "Verify your email — AetherSchedule",
             "<p>Welcome!</p><p><a href=\"{{verify_url}}\">Verify your email</a></p>",
             "Welcome! Verify your email: {{verify_url}}"),
            ("verify_email", "zh-hans", "验证您的邮箱 — AetherSchedule",
             "<p>欢迎！</p><p><a href=\"{{verify_url}}\">验证邮箱</a></p>",
             "欢迎！验证邮箱：{{verify_url}}"),
            ("reset_password", "en", "Reset your password — AetherSchedule",
             "<p><a href=\"{{reset_url}}\">Reset password</a></p>",
             "Reset password: {{reset_url}}"),
            ("reset_password", "zh-hans", "重置密码 — AetherSchedule",
             "<p><a href=\"{{reset_url}}\">重置密码</a></p>",
             "重置密码：{{reset_url}}"),
            ("org_invitation", "en", "You're invited to join {{org_name}}",
             "<p><b>{{inviter_name}}</b> invited you to <b>{{org_name}}</b> as {{role}}.</p><p><a href=\"{{invite_url}}\">Accept</a></p>",
             "Accept invitation: {{invite_url}}"),
            ("org_invitation", "zh-hans", "您被邀请加入 {{org_name}}",
             "<p><b>{{inviter_name}}</b> 邀请您以 {{role}} 身份加入 <b>{{org_name}}</b>。</p><p><a href=\"{{invite_url}}\">接受邀请</a></p>",
             "接受邀请：{{invite_url}}"),
            ("booking_confirmation", "en", "Booking confirmed: {{event_name}} — {{when_local}}",
             "<p>Your booking is confirmed.</p><p><a href=\"{{manage_url}}\">Manage</a></p>",
             "Confirmed. Manage: {{manage_url}}"),
            ("booking_confirmation", "zh-hans", "预约已确认：{{event_name}} — {{when_local}}",
             "<p>您的预约已确认。</p><p><a href=\"{{manage_url}}\">管理预约</a></p>",
             "预约已确认。管理：{{manage_url}}"),
            ("booking_rescheduled", "en", "Booking rescheduled: {{event_name}} — {{when_local}}",
             "<p>Your booking was moved.</p><p><a href=\"{{manage_url}}\">Manage</a></p>",
             "Rescheduled. Manage: {{manage_url}}"),
            ("booking_cancelled", "en", "Booking cancelled: {{event_name}}",
             "<p>Your booking was cancelled.</p>", "Cancelled."),
            ("booking_reminder", "en", "Reminder: {{event_name}} — {{when_local}}",
             "<p>Upcoming: {{event_name}}.</p><p><a href=\"{{manage_url}}\">Manage</a></p>",
             "Reminder. Manage: {{manage_url}}"),
            ("waitlist_promoted", "en", "A slot opened up: {{event_name}}",
             "<p><a href=\"{{offer_url}}\">Claim before {{expires_at}}</a></p>",
             "Claim: {{offer_url}}"),
            ("waitlist_promoted", "zh-hans", "有空位开放：{{event_name}}",
             "<p><a href=\"{{offer_url}}\">在 {{expires_at}} 前认领</a></p>",
             "认领：{{offer_url}}"),
            ("welcome_sequence", "en", "Welcome to AetherSchedule",
             "<p>Hi {{name}}, your workspace is ready.</p>",
             "Hi {{name}}, your workspace is ready."),
            ("welcome_sequence", "zh-hans", "欢迎使用 AetherSchedule",
             "<p>您好 {{name}}，您的工作区已就绪。</p>",
             "您好 {{name}}，您的工作区已就绪。"),
        ]
        for key, locale, subject, html, text in templates:
            _, was_created = NotificationTemplate.objects.get_or_create(
                key=key, locale=locale, defaults={"subject": subject, "body_html": html, "body_text": text},
            )
            created += int(was_created)
        self.stdout.write(f"notification_templates: {len(templates)} ensured")

        # Legacy pricing-plan records are deactivated during initialization.
        # Current entitlement behavior is implemented by core.entitlements.
        PricingPlan.objects.filter(is_active=True).update(is_active=False)
        self.stdout.write("pricing_plans: legacy active records deactivated")

        # --- legal pages (production copy, editable in the admin) -----------------
        from apps.platform.management.commands.legal_content import LEGAL_PAGES

        legal = LEGAL_PAGES
        for slug, title, body in legal:
            page, was_created = LegalPage.objects.get_or_create(slug=slug, defaults={"title": title, "body_md": body})
            created += int(was_created)
            # upgrade legacy placeholder copies left by earlier v3 seeds
            if not was_created and "Placeholder" in page.body_md:
                page.title, page.body_md = title, body
                page.save(update_fields=["title", "body_md", "updated_at"])
        self.stdout.write(f"legal_pages: {len(legal)} ensured")

        # --- feature flags (payments OFF by default) ------------------------------
        flags = [
            ("payments_enabled", "Retained for feature-flag compatibility; payment processing is deployment-specific", False),
            ("impersonation_enabled", "Allow platform admin impersonation (audit-logged)", True),
            ("waitlist_enabled", "Enable waitlist with auto-promotion", True),
            ("hold_and_confirm", "Two-phase hold-and-confirm booking", True),
            ("solver_recommendations", "Smart scheduling recommendations", True),
        ]
        for key, desc, enabled in flags:
            _, was_created = FeatureFlag.objects.get_or_create(
                key=key, defaults={"description": desc, "is_enabled_globally": enabled},
            )
            created += int(was_created)
        self.stdout.write(f"feature_flags: {len(flags)} ensured")

        # --- CMS testimonials placeholder (renders from DB, admin-editable) --------
        if not CmsTestimonial.objects.exists():
            CmsTestimonial.objects.create(
                author="AetherSchedule Team",
                org_name="AetherSchedule",
                body="Publish your booking page and let the scheduling engine handle the rest.",
                is_published=False, sort_order=0,
            )
            self.stdout.write("cms_testimonials: placeholder ensured (unpublished)")

        # --- system role templates ---------------------------------------------------
        for role_key, perms in ROLE_PERMISSIONS.items():
            obj, was_created = Role.objects.get_or_create(
                key=role_key, org=None,
                defaults={"name": role_key.replace("_", " ").title(), "permissions": perms, "is_system": True},
            )
            created += int(was_created)
        self.stdout.write(f"roles: {len(ROLE_PERMISSIONS)} system templates ensured")

        self.stdout.write(self.style.SUCCESS(f"Seed complete — {created} rows created, everything else already present."))
