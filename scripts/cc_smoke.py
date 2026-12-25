#!/usr/bin/env python3
"""AetherSchedule — Customer Close LIVE smoke script.

Verifies the autonomous sales stack against a RUNNING stack (postgres +
redis + aether-ai with the four pulled models):

  1. health: Django /healthz, vault reachable, models inventory (auto-pull check)
  2. vault round-trip: set price -> floor -> clamped quote (audited)
  3. FULL CYCLE: scout-style lead -> research -> psych -> draft -> review
  4. voice: synthesize with the default profile (XTTS/espeak/tone chain)
  5. tool registry: every cc_*/scout_* tool dispatchable

Usage (inside the stack):
    docker compose exec django python scripts/cc_smoke.py
or locally against a running dev stack:
    python scripts/cc_smoke.py --base-url http://localhost:8000 --admin-url http://localhost:8080

Needs DJANGO_SETTINGS_MODULE + a configured environment (the docker entrypoint
provides them). Exit code 0 = all checks passed.
"""
from __future__ import annotations

import argparse
import json
import os
import sys


def _setup_django() -> None:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django

    django.setup()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--company", default="Smoke Test Dental Group")
    parser.add_argument("--sku", default="smoke-pro")
    parser.add_argument("--voice", default="", help="voice profile name (optional)")
    parser.add_argument("--skip-models", action="store_true",
                        help="skip the Ollama model inventory check")
    args = parser.parse_args()

    _setup_django()

    from django.conf import settings

    failures: list[str] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
        if not ok:
            failures.append(name)

    print("== 1. stack health ==")
    from core.local_ai import ai_health, model_inventory

    health = ai_health()
    check("local AI server reachable", health["online"],
          f"base={health['base_url']} model={health['model']}")
    if not args.skip_models:
        inv = model_inventory()
        for role, info in inv.items():
            check(f"model[{role}] {info['wanted']} installed", info["installed"])

    print("== 2. vault ==")
    from apps.customer_close.services import vault_access

    vault_access.ensure_schema()
    vault_access.set_price(args.sku, 500.0, name="Smoke Pro", actor_id="smoke")
    quote = vault_access.quote_price(args.sku, 4, actor_id="smoke")
    check("vault quote round-trip", quote.get("total") == 2000.0, str(quote))
    status = vault_access.vault_status()
    check("vault reachable + encrypted", status.get("reachable") is True
          and status.get("encrypted") is True, json.dumps(status))

    print("== 3. full cycle ==")
    from apps.customer_close.models import CC_Lead
    from apps.customer_close.services.orchestrator import orchestrate_lead

    lead = CC_Lead.objects.create(
        company=args.company, domain="",
        contact_name="Smoke Tester", contact_email="",
        research_notes="We urgently need pricing for 20 seats this quarter.",
        source="manual", tags=["smoke"],
    )
    run = orchestrate_lead(str(lead.id), sku=args.sku, voice=args.voice,
                           skip_research=True, actor_id="smoke")
    check("pipeline done", run.status == "done", f"engine={run.engine}")
    check("psych stage produced intent", bool((run.state or {}).get("psych", {}).get("intent")),
          str((run.state or {}).get("psych", {}).get("intent")))
    check("draft produced + reviewed ok",
          bool((run.state or {}).get("draft", {}).get("body"))
          and (run.state or {}).get("review", {}).get("ok") is True)

    print("== 4. voice ==")
    from apps.customer_close.models import CC_VoiceMessage
    from apps.customer_close.services.voice_engine import create_profile, engines_available, synthesize

    engines = engines_available()
    print(f"  engines: {engines}")
    profile = create_profile(args.voice or settings.CC_DEFAULT_VOICE)
    msg = CC_VoiceMessage.objects.create(profile=profile, text="Smoke test message from Aether.")
    synthesize(msg)
    check("voice synthesis produced audio", msg.status == "done",
          f"engine={msg.engine_used} duration={msg.duration_seconds}s")
    if msg.file_path and os.path.exists(msg.file_path):
        os.unlink(msg.file_path)

    print("== 5. tool registry ==")
    from core.local_ai import registry_snapshot

    names = {t["name"] for t in registry_snapshot()}
    expected = {"scout_search", "scout_crawl", "scout_signal_intake", "cc_psych_profile",
                "cc_draft_message", "cc_vault_quote", "cc_voice_synthesize",
                "cc_orchestrate_lead", "cc_operator_observe", "cc_operator_act"}
    missing = expected - names
    check("all sales tools registered", not missing, f"missing={sorted(missing)}" if missing
          else f"{len(expected)} tools")

    print()
    if failures:
        print(f"SMOKE FAILED: {len(failures)} check(s): {failures}")
        return 1
    print("SMOKE OK — the autonomous sales stack is fully operational.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
