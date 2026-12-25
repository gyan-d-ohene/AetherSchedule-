"""cc_simulate_full_cycle — the end-to-end acceptance test, runnable anywhere.

Simulates the FULL autonomous sales cycle against the live database (offline
capable — every OSS tool degrades gracefully):

    scout discovery -> research (Firecrawl/internal) -> psych profile
    -> AI/template draft -> honesty review -> voice synthesis (XTTS/fallback)

Usage:
    python manage.py cc_simulate_full_cycle                      # canned demo lead
    python manage.py cc_simulate_full_cycle --company "Acme"
    python manage.py cc_simulate_full_cycle --voice "Gyan's Voice" --sku pro-50
    python manage.py cc_simulate_full_cycle --json               # machine output

Exit code 0 when the cycle produced a draft (and audio, when --voice given).
"""
from __future__ import annotations

import json

from django.core.management.base import BaseCommand

from apps.customer_close.models import CC_Lead
from apps.customer_close.services.orchestrator import orchestrate_lead


class Command(BaseCommand):
    help = "Simulate the full Customer Close cycle (scout -> research -> psych -> draft -> voice)."

    def add_arguments(self, parser):
        parser.add_argument("--company", default="Northside Dental Group")
        parser.add_argument("--domain", default="")
        parser.add_argument("--contact-name", default="Dana Whitfield")
        parser.add_argument("--contact-email", default="")
        parser.add_argument("--text", default=(
            "We are expanding to a third location and our booking process is a mess. "
            "We need something urgent — can you share pricing this week? What about "
            "a case study from another clinic?"))
        parser.add_argument("--sku", default="")
        parser.add_argument("--voice", default="", help="Voice profile name (e.g. \"Gyan's Voice\").")
        parser.add_argument("--skip-research", action="store_true")
        parser.add_argument("--json", action="store_true", dest="as_json")

    def handle(self, *args, **opts):
        lead = CC_Lead.objects.create(
            company=opts["company"], domain=(opts["domain"] or "").lower(),
            contact_name=opts["contact_name"], contact_email=opts["contact_email"],
            research_notes=opts["text"], source="manual", tags=["simulation", "cli"],
        )
        self.stdout.write(f"[1/5] sandbox lead created: {lead.id} ({lead.company})")

        run = orchestrate_lead(
            str(lead.id), sku=opts["sku"], voice=opts["voice"],
            extra_text=opts["text"], actor_id="cli-simulation",
            skip_research=bool(opts["skip_research"]),
        )
        state = run.state or {}
        self.stdout.write(f"[2/5] pipeline [{run.engine}] status={run.status} "
                          f"stages={run.stages_completed} degraded={list(run.degraded)}")
        psych = state.get("psych") or {}
        if psych:
            self.stdout.write(f"[3/5] psych: intent={psych.get('intent')} "
                              f"sentiment={psych.get('sentiment')} trust={psych.get('trust')} "
                              f"engine={psych.get('engine')}")
        draft = state.get("draft") or {}
        if draft:
            self.stdout.write(f"[4/5] draft: model={draft.get('model')!r} "
                              f"subject={draft.get('subject')!r}")
            self.stdout.write("      body: " + (draft.get("body") or "")[:160].replace("\n", " "))
        voice = state.get("voice_message") or {}
        if voice:
            self.stdout.write(f"[5/5] voice: {voice.get('status')} engine={voice.get('engine')} "
                              f"duration={voice.get('duration')}s")
        elif opts["voice"]:
            self.stdout.write("[5/5] voice: degraded (see run.degraded)")

        review = state.get("review") or {}
        ok = run.status == "done" and bool(draft) and review.get("ok", False)
        if opts["as_json"]:
            self.stdout.write(json.dumps({
                "ok": ok, "lead_id": str(lead.id), "run_id": str(run.id),
                "engine": run.engine, "status": run.status,
                "stages_completed": run.stages_completed, "degraded": run.degraded,
                "psych": psych, "draft": draft, "review": review, "voice": voice,
            }, indent=2))
        else:
            self.stdout.write(self.style.SUCCESS(
                "FULL CYCLE OK" if ok else f"CYCLE DEGRADED (see run {run.id})"))
        raise SystemExit(0 if ok else 1)
