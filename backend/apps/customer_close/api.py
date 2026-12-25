"""Customer Close REST surface (/api/v1/cc/*) — STRICTLY INTERNAL.

Every view is platform-admin-only (auth="user", staff=True → IsPlatformAdmin
enforced by core.api). This app is NEVER exposed to end users, the mobile
app, or the marketplace; there is deliberately no public documentation.
"""
from __future__ import annotations

from django.http import JsonResponse

from core import linkedin
from core.api import ApiError, api_route

from apps.customer_close import linkedin as cc_linkedin
from apps.customer_close import services
from apps.customer_close.models import (CC_Lead, CcDeal, CcRun, CcVault,
                                        CrmLead)


def _lead(lead_id) -> CrmLead:
    lead = CrmLead.objects.filter(id=lead_id).first()
    if not lead:
        raise ApiError(404, "lead_not_found", "Lead not found.")
    return lead


@api_route(methods=("GET",), auth="user", staff=True, rate="60/60")
def leads_list(request):
    status = request.GET.get("status")
    qs = CrmLead.objects.all()
    if status:
        qs = qs.filter(status=status)
    items = [{
        "id": str(l.id), "business_name": l.business_name, "domain": l.domain,
        "segment": l.segment, "status": l.status, "fit_score": l.fit_score,
        "est_monthly_value": l.est_monthly_value,
        "contact_email": l.contact_email, "contact_phone": l.contact_phone,
        "updated_at": l.updated_at.isoformat(),
    } for l in qs[:200]]
    return JsonResponse({"items": items, "total": len(items)})


@api_route(methods=("POST",), auth="user", staff=True, rate="10/60")
def lead_research(request, lead_id):
    """Deep-research a lead via the reasoner (vault-grounded)."""
    lead = _lead(lead_id)
    out = services.run_research(lead)
    return JsonResponse({"lead_id": str(lead.id), "research": out,
                         "fit_score": lead.fit_score, "status": lead.status})


@api_route(methods=("POST",), auth="user", staff=True, rate="10/60")
def lead_negotiate(request, lead_id):
    lead = _lead(lead_id)
    deal, _ = CcDeal.objects.get_or_create(lead=lead)
    if (request.json or {}).get("value_monthly"):
        deal.value_monthly = int(request.json["value_monthly"])
        deal.save(update_fields=["value_monthly", "updated_at"])
    out = services.run_negotiation(lead, deal,
                                   latest_objection=(request.json or {}).get("objection", ""))
    return JsonResponse({"deal_stage": deal.stage, "plan": out})


@api_route(methods=("POST",), auth="user", staff=True, rate="10/60")
def lead_close_check(request, lead_id):
    lead = _lead(lead_id)
    deal, _ = CcDeal.objects.get_or_create(lead=lead)
    out = services.close_readiness(lead, deal)
    return JsonResponse({"readiness": out})


@api_route(methods=("POST",), auth="user", staff=True, rate="10/60")
def lead_voice_script(request, lead_id):
    lead = _lead(lead_id)
    goal = (request.json or {}).get("goal") or "book a closing call"
    out = services.voice_script(lead, goal)
    return JsonResponse({"script": out})


@api_route(methods=("POST",), auth="user", staff=True, rate="10/60")
def hunt_plan(request):
    out = services.run_hunt(request.json or {})
    return JsonResponse({"plan": out})


@api_route(methods=("GET",), auth="user", staff=True, rate="60/60")
def vault_list(request):
    qs = CcVault.objects.all()
    kind = request.GET.get("kind")
    if kind:
        qs = qs.filter(kind=kind)
    return JsonResponse({"items": [{
        "id": str(v.id), "kind": v.kind, "title": v.title,
        "content": v.content[:600], "lead": str(v.lead_id) if v.lead_id else None,
        "source": v.source, "created_at": v.created_at.isoformat(),
    } for v in qs[:200]], "total": qs.count()})


@api_route(methods=("POST",), auth="user", staff=True, rate="30/60")
def vault_ingest(request):
    body = request.json or {}
    if not (body.get("title") and body.get("content")):
        raise ApiError(400, "invalid_body", "title and content are required.")
    lead = CrmLead.objects.filter(id=body.get("lead_id")).first() if body.get("lead_id") else None
    row = services.vault_ingest(kind=body.get("kind") or "intel",
                                title=body["title"], content=body["content"],
                                lead=lead, keywords=body.get("keywords", ""),
                                source="operator")
    return JsonResponse({"id": str(row.id)})


# --------------------------------------------------------------------------------------
# LinkedIn surfaces (house research / daily topics / profile audits)
# --------------------------------------------------------------------------------------

@api_route(methods=("GET",), auth="user", staff=True, rate="60/60")
def linkedin_status(request):
    return JsonResponse(linkedin.health())


@api_route(methods=("GET",), auth="user", staff=True, rate="10/300")
def linkedin_auth_url(request):
    """Step 1 of connecting: the operator opens this URL, authorizes, and
    pastes the resulting ?code= into linkedin_oauth_callback."""
    if not (linkedin.client_id() and linkedin.client_secret()):
        raise ApiError(503, "linkedin_unconfigured",
                       "Set LINKEDIN_CLIENT_ID and LINKEDIN_CLIENT_SECRET in "
                       "Configuration → LinkedIn first.")
    return JsonResponse({"authorization_url": linkedin.authorization_url(),
                         "redirect_uri": linkedin.redirect_uri()})


@api_route(methods=("POST",), auth="user", staff=True, rate="10/300")
def linkedin_oauth_callback(request):
    """Step 2: exchange the pasted authorization code; tokens land encrypted
    in the Bootstrap Store."""
    code = ((request.json or {}).get("code") or "").strip()
    if not code:
        raise ApiError(400, "missing_code", "Paste the OAuth ?code= parameter.")
    result = linkedin.exchange_code(code)
    if not result.get("ok"):
        raise ApiError(400, "linkedin_exchange_failed", str(result.get("error")))
    ok, _me, err = linkedin.me()  # resolves + persists the member URN
    return JsonResponse({"ok": True, "member_resolved": bool(ok), "error": err})


@api_route(methods=("POST",), auth="user", staff=True, rate="10/60")
def linkedin_research(request):
    """LinkedIn-backed prospect research: {"query": "vanity-name-or-text",
    "lead_id": optional} → reasoner digest into CcVault."""
    body = request.json or {}
    query = str(body.get("query") or "").strip()
    if not query:
        raise ApiError(400, "missing_field", "Field 'query' is required.")
    lead = CrmLead.objects.filter(id=body.get("lead_id")).first() if body.get("lead_id") else None
    out = cc_linkedin.linkedin_research(query, lead=lead)
    return JsonResponse(out)


@api_route(methods=("POST",), auth="user", staff=True, rate="10/60")
def linkedin_topic(request):
    """Today's house topic. {"auto_publish": bool} — drafts by default."""
    auto = bool((request.json or {}).get("auto_publish"))
    out = cc_linkedin.daily_house_topic(auto_publish=auto)
    if not out.get("ok"):
        raise ApiError(502, "cc_topic_failed", str(out.get("error")))
    return JsonResponse(out)


@api_route(methods=("POST",), auth="user", staff=True, rate="10/60")
def linkedin_profile_audit(request):
    out = cc_linkedin.house_profile_audit()
    return JsonResponse({"audit": out})


@api_route(methods=("GET",), auth="user", staff=True, rate="60/60")
def cc_status(request):
    """Health + component summary for the internal CC console."""
    from apps.customer_close.services.voice_engine import engines_available

    from apps.customer_close.services.operator_sdk import operator_status

    return JsonResponse({
        "ok": True,
        "leads": CrmLead.objects.count() + CC_Lead.objects.count(),
        "deals": CcDeal.objects.count(),
        "runs": CcRun.objects.count(),
        "vault_entries": CcVault.objects.count(),
        "operator": operator_status(),
        "voice_engines": engines_available(),
    })


@api_route(methods=("GET",), auth="user", staff=True, rate="60/60")
def runs_list(request):
    kind = request.GET.get("kind")
    qs = CcRun.objects.all()
    if kind:
        qs = qs.filter(kind=kind)
    return JsonResponse({"items": [{
        "id": str(r.id), "kind": r.kind, "status": r.status,
        "lead": str(r.lead_id) if r.lead_id else None,
        "outcome": r.outcome, "error": r.error,
        "created_at": r.created_at.isoformat(),
    } for r in qs[:100]], "total": qs.count()})


# ======================================================================================
# Close-pipeline surfaces (psych → draft → review → deliver; voice; operator SDK)
# ======================================================================================

@api_route(methods=("POST",), auth="user", staff=True, rate="30/60")
def leads_create(request):
    """Accepts both generations: {"company": …} (close-pipeline CC_Lead) or
    {"business_name": …} (reasoner-hunt CrmLead)."""
    body = request.json or {}
    company = (body.get("company") or "").strip()
    if company:
        lead = CC_Lead.objects.create(
            company=company[:200],
            domain=(body.get("domain") or "")[:200],
            contact_name=(body.get("contact_name") or "")[:120],
            contact_email=(body.get("contact_email") or ""),
            research_notes=(body.get("research_notes") or body.get("research_md") or ""),
        )
        return JsonResponse({"id": str(lead.id), "company": lead.company,
                             "stage": lead.stage}, status=201)
    name = (body.get("business_name") or "").strip()
    if not name:
        raise ApiError(400, "invalid_body", "company or business_name is required.")
    lead = CrmLead.objects.create(
        business_name=name[:200],
        domain=(body.get("domain") or "")[:200],
        contact_name=(body.get("contact_name") or "")[:120],
        contact_email=(body.get("contact_email") or ""),
        contact_phone=(body.get("contact_phone") or "")[:40],
        segment=(body.get("segment") or "")[:80],
        region=(body.get("region") or "")[:80],
        source="manual",
        pain_points=body.get("pain_points") or [],
        est_monthly_value=int(body.get("est_monthly_value") or 0),
    )
    return JsonResponse({"id": str(lead.id), "status": lead.status})


def _cc_lead_or_404(lead_id):
    """Resolve a lead in either generation: close-pipeline CC_Lead first."""
    lead = CC_Lead.objects.filter(id=lead_id).first()
    if lead:
        return lead, True
    lead = CrmLead.objects.filter(id=lead_id).first()
    if not lead:
        raise ApiError(404, "lead_not_found", "Lead not found.")
    return lead, False


@api_route(methods=("GET", "PATCH", "DELETE"), auth="user", staff=True, rate="60/60")
def lead_detail(request, lead_id):
    lead, is_cc = _cc_lead_or_404(lead_id)
    if request.method == "GET":
        if is_cc:
            return JsonResponse({
                "id": str(lead.id), "company": lead.company, "domain": lead.domain,
                "contact_name": lead.contact_name, "contact_email": lead.contact_email,
                "stage": lead.stage, "intent_score": lead.intent_score,
                "psych_state": lead.psych_state,
                "updated_at": lead.updated_at.isoformat(),
            })
        return JsonResponse({"id": str(lead.id), "business_name": lead.business_name,
                             "stage": lead.status, "domain": lead.domain})
    if request.method == "PATCH":
        body = request.json or {}
        if is_cc:
            if body.get("stage"):
                lead.stage = str(body["stage"])[:16]
            for f in ("contact_name", "contact_email", "domain"):
                if body.get(f) is not None:
                    setattr(lead, f, str(body[f]))
            lead.save()
            return JsonResponse({"id": str(lead.id), "company": lead.company,
                                 "stage": lead.stage})
        if body.get("stage"):
            lead.status = str(body["stage"])[:16]
        lead.save()
        return JsonResponse({"id": str(lead.id), "stage": lead.status})
    # DELETE
    lead.delete()
    return JsonResponse({"ok": True})


@api_route(methods=("POST",), auth="user", staff=True, rate="30/60")
def lead_profile(request, lead_id):
    """Sales-psychologist snapshot for the lead (+optional extra text)."""
    lead, is_cc = _cc_lead_or_404(lead_id)
    if not is_cc:
        raise ApiError(400, "wrong_generation",
                       "This endpoint operates on close-pipeline leads (created "
                       "with 'company').")
    from apps.customer_close.services.psych_profile import profile_lead

    metrics = profile_lead(lead, extra_text=str((request.json or {}).get("text", "")))
    return JsonResponse({
        "id": str(metrics.id), "lead": str(lead.id),
        "primary_intent": metrics.primary_intent, "engine": metrics.engine,
        "sentiment_compound": metrics.sentiment_compound,
        "trust_index": metrics.trust_index, "urgency_index": metrics.urgency_index,
        "price_sensitivity": metrics.price_sensitivity,
        "persuasion_plan": metrics.persuasion_plan,
    })


@api_route(methods=("POST",), auth="user", staff=True, rate="10/60")
def lead_orchestrate(request, lead_id):
    """Full close pipeline: research → psych → persuasion → draft → review →
    (optional voice) → deliver. Returns 201 with the run state."""
    lead, is_cc = _cc_lead_or_404(lead_id)
    if not is_cc:
        raise ApiError(400, "wrong_generation",
                       "Orchestration operates on close-pipeline leads.")
    from apps.customer_close.services.orchestrator import orchestrate_lead

    body = request.json or {}
    run = orchestrate_lead(
        str(lead.id),
        channel=str(body.get("channel") or "email"),
        sku=str(body.get("sku") or ""),
        qty=int(body.get("qty") or 1),
        voice=str(body.get("voice") or ""),
        extra_text=str(body.get("text") or body.get("extra_text") or ""),
        actor_id=str(getattr(getattr(request, "user", None), "id", "") or ""),
        skip_research=bool(body.get("skip_research")),
    )
    state = run.state or {}
    return JsonResponse({
        "id": str(run.id), "status": run.status, "engine": run.engine,
        "stages_completed": run.stages_completed, "degraded": run.degraded,
        "psych": state.get("psych"), "draft": state.get("draft"),
        "review": state.get("review"), "voice_message": state.get("voice_message"),
    }, status=201)


@api_route(methods=("POST",), auth="user", staff=True, rate="10/60")
def pipeline_simulate(request):
    """One-shot acceptance path: create a lead, run the pipeline, return the
    psych / draft / review result — the whole engine over a single POST."""
    from apps.customer_close.services.orchestrator import orchestrate_lead

    body = request.json or {}
    company = (body.get("company") or "").strip()
    if not company:
        raise ApiError(400, "invalid_body", "Field 'company' is required.")
    lead = CC_Lead.objects.create(
        company=company[:200], domain=(body.get("domain") or "")[:200],
        contact_name=(body.get("contact_name") or "")[:120],
        contact_email=(body.get("contact_email") or ""),
        research_notes=(body.get("research_notes") or ""),
    )
    run = orchestrate_lead(
        str(lead.id), skip_research=bool(body.get("skip_research", True)),
        extra_text=str(body.get("text") or ""),
        actor_id=str(getattr(getattr(request, "user", None), "id", "") or ""),
    )
    state = run.state or {}
    return JsonResponse({
        "id": str(run.id), "lead_id": str(lead.id), "status": run.status,
        "engine": run.engine, "degraded": run.degraded,
        "psych": state.get("psych"), "draft": state.get("draft"),
        "review": state.get("review"),
    }, status=201)


@api_route(methods=("GET",), auth="user", staff=True, rate="60/60")
def metrics_summary(request):
    from apps.customer_close.models import (CC_Lead, CC_Message,
                                            CC_PipelineRun, CC_PsychMetrics)

    return JsonResponse({
        "leads": CC_Lead.objects.count() + CrmLead.objects.count(),
        "psych_snapshots": CC_PsychMetrics.objects.count(),
        "messages": CC_Message.objects.count(),
        "pipeline_runs": CC_PipelineRun.objects.count(),
        "won_deals": CcDeal.objects.filter(stage="closed_won").count(),
        "runs": CcRun.objects.count(),
    })


# ---- voice -----------------------------------------------------------------------------

@api_route(methods=("POST",), auth="user", staff=True, rate="30/60")
def voice_profile_create(request):
    from apps.customer_close.services.voice_engine import create_profile

    body = request.json or {}
    profile = create_profile(
        str(body.get("name") or ""), language=str(body.get("language") or "en"),
        sample_paths=body.get("sample_paths") or [],
        notes=str(body.get("notes") or ""))
    return JsonResponse({"id": str(profile.id), "name": profile.name,
                         "engine": profile.engine, "status": profile.status}, status=201)


@api_route(methods=("GET",), auth="user", staff=True, rate="60/60")
def voice_profiles_list(request):
    from apps.customer_close.models import CC_VoiceProfile

    return JsonResponse({"items": [{
        "id": str(p.id), "name": p.name, "engine": p.engine, "status": p.status,
        "language": p.language,
    } for p in CC_VoiceProfile.objects.all()[:100]], "total":
        CC_VoiceProfile.objects.count()})


@api_route(methods=("POST",), auth="user", staff=True, rate="30/60")
def voice_synthesize(request):
    from apps.customer_close.services.voice_engine import synthesize_text

    body = request.json or {}
    msg = synthesize_text(str(body.get("profile") or ""),
                          str(body.get("text") or ""))
    return JsonResponse({"id": str(msg.id), "status": msg.status,
                         "engine_used": msg.engine_used,
                         "duration_seconds": msg.duration_seconds,
                         "file_path": msg.file_path}, status=201)


@api_route(methods=("GET",), auth="user", staff=True, rate="60/60")
def voice_message_detail(request, message_id):
    from apps.customer_close.models import CC_VoiceMessage

    msg = CC_VoiceMessage.objects.filter(id=message_id).first()
    if not msg:
        raise ApiError(404, "voice_message_not_found", "Voice message not found.")
    return JsonResponse({"id": str(msg.id), "status": msg.status,
                         "engine_used": msg.engine_used,
                         "duration_seconds": msg.duration_seconds,
                         "sample_rate": msg.sample_rate,
                         "file_path": msg.file_path, "error": msg.error})


# ---- operator SDK -----------------------------------------------------------------------

@api_route(methods=("GET",), auth="user", staff=True, rate="60/60")
def operator_status(request):
    from apps.customer_close.services.operator_sdk import operator_status

    return JsonResponse(operator_status())


@api_route(methods=("POST",), auth="user", staff=True, rate="30/60")
def operator_session_start(request):
    from apps.customer_close.services.operator_sdk import (OperatorError,
                                                           OperatorSession)

    body = request.json or {}
    try:
        session = OperatorSession.start(str(body.get("goal") or ""),
                                        operator=getattr(request, "user", None))
    except OperatorError as exc:
        raise ApiError(403, "operator_refused", str(exc))
    return JsonResponse({"id": str(session.session.id), "status":
                         session.session.status, "budget": session.session.budget},
                        status=201)


@api_route(methods=("POST",), auth="user", staff=True, rate="120/60")
def operator_session_act(request, session_id):
    from apps.customer_close.models import CC_OperatorSession
    from apps.customer_close.services.operator_sdk import (OperatorError,
                                                           OperatorSession)

    row = CC_OperatorSession.objects.filter(id=session_id).first()
    if not row:
        raise ApiError(404, "session_not_found", "Operator session not found.")
    body = request.json or {}
    try:
        result = OperatorSession(row).execute(str(body.get("action") or ""),
                                              body.get("args") or {})
    except OperatorError as exc:
        raise ApiError(403, "operator_refused", str(exc))
    return JsonResponse(result)
