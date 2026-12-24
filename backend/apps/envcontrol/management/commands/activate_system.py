"""Exit dormant boot — activate the system from the command line.

Equivalent to pressing "Activate system" in the operator console's .env
Dashboard, but scriptable for headless/CI deployments:

    python manage.py activate_system --yes          # all surfaces on
    python manage.py activate_system --yes --registration-off

Idempotent: safe to run on every boot (e.g. after migrate in the entrypoint).
"""
from django.core.management.base import BaseCommand

import aether_shared.runtime_config as rc


class Command(BaseCommand):
    help = "Activate the system (exit dormant boot): master kill off, surfaces on."

    def add_arguments(self, parser):
        parser.add_argument("--yes", action="store_true", help="Do not ask for confirmation.")
        parser.add_argument("--registration-off", action="store_true",
                            help="Leave the public registration surface closed.")

    def handle(self, *args, **opts):
        state = rc.get_system_state(force=True)
        if not state.get("master_kill") and not state.get("setup_mode"):
            self.stdout.write("System already active — nothing to do.")
            return
        if not opts["yes"]:
            answer = input("Activate all surfaces and clear the master kill? [y/N] ")
            if answer.strip().lower() not in ("y", "yes"):
                self.stdout.write("Aborted.")
                return
        surfaces = {s: True for s in rc.SURFACES}
        if opts["registration_off"]:
            surfaces["registration"] = False
        new_state = rc.put_state(master_kill=False, kill_all=False, setup_mode=False, surfaces=surfaces)
        from apps.envcontrol.services import audit_config

        audit_config("setup.complete", key="boot", new_masked=str(surfaces), actor="management_command")
        self.stdout.write(self.style.SUCCESS(
            f"System activated (config_version={new_state.get('config_version')})."
        ))
