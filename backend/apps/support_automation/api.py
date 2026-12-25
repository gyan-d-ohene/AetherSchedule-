"""Support automation REST surface (/api/v1/support/*).

  POST /api/v1/support/email/inbound       — email webhook (provider POST / test harness)
  GET  /api/v1/support/whatsapp/webhook    — Meta verification handshake
  POST /api/v1/support/whatsapp/webhook    — WhatsApp inbound (Waha / Meta Cloud)
  POST /api/v1/support/voice/webhook       — Twilio Voice gather callback (TwiML out)
  GET  /api/v1/support/tickets             — staff: unified ticket inbox
  GET  /api/v1/support/tickets/<id>        — staff: full thread
  POST /api/v1/support/tickets/<id>/reply  — staff: manual reply (any channel)
  POST /api/v1/support/tickets/<id>/state  — staff: status/priority/assignment
  GET  /api/v1/support/handoff-queue       — staff: AI-flagged tickets (One-inbox Handoff)
  POST /api/v1/support/handoff/<id>/claim   — staff: claim the ticket
  POST /api/v1/support/handoff/<id>/suggest — staff: (re)generate suggested reply
  POST /api/v1/support/handoff/<id>/send    — staff: one-tap send + resolve
"""
from __future__ import annotations

from aether_shared.utils import utcnow as aether_utils

from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt

from core import message_sender
from core.api import ApiError, api_route

from apps.support_automation import bots, intelligence
from apps.support_automation.models import SupportTicket


# --------------------------------------------------------------------------------------
# bot webhooks (signature/verification handled per provider where applicable)
# --------------------------------------------------------------------------------------

@csrf_exempt
def email_inbound(request):
    """Provider inbound-email webhook (or the IMAP harness): JSON
    {"from", "subject", "text", "message_id"}."""
    if request.method != "POST":
        return HttpResponse(status=405)
    try:
        body = request.json
    except Exception:  # noqa: BLE001
        body = {}
    from_addr = str(body.get("from") or "")
    text = str(body.get("text") or "")
    if not (from_addr and text):
        return JsonResponse({"error": {"code": "invalid_payload",
                                       "message": "from and text are required"}}, status=400)
    processed = bots.handle_email_inbound(
        from_addr=from_addr, subject=str(body.get("subject") or ""),
        text=text, external_ref=str(body.get("message_id") or ""))
    return JsonResponse({"ok": True, "processed": processed})


@csrf_exempt
def whatsapp_webhook(request):
    """GET: Meta subscription verification. POST: Waha / Meta inbound."""
    if request.method == "GET":
        challenge = request.GET.get("hub.challenge", "")
        token = request.GET.get("hub.verify_token", "")
        try:
            from core.message_sender import _cfg

            expected = _cfg("whatsapp_verify_token", "aether-support")
        except Exception:  # noqa: BLE001
            expected = "aether-support"
        if token == expected and challenge:
            return HttpResponse(challenge)
        return HttpResponse(status=403)
    try:
        payload = request.json
    except Exception:  # noqa: BLE001
        return JsonResponse({"ok": True})
    # DeepSeek latency stays off the webhook path — enqueue for support-worker
    from apps.support_automation.tasks import process_whatsapp_payload

    process_whatsapp_payload.delay({"_provider": message_sender.whatsapp_provider(),
                                    "_body": payload})
    return JsonResponse({"ok": True, "queued": True})


@csrf_exempt
def voice_webhook(request):
    """Twilio Voice callback: SpeechResult → bot reply → TwiML."""
    if request.method != "POST":
        return HttpResponse(status=405)
    call_sid = request.POST.get("CallSid", "")
    from_number = request.POST.get("From", "")
    transcript = (request.POST.get("SpeechResult") or "").strip()
    if not transcript:
        # no speech captured — polite reprompt
        return HttpResponse(bots.voice_twiml_response(
            "Sorry, I didn't catch that. Could you repeat it once more?"),
            content_type="text/xml")
    out = bots.handle_voice_inbound(call_sid=call_sid, from_number=from_number,
                                    transcript=transcript)
    twiml = bots.voice_twiml_response(out["reply"])
    return HttpResponse(twiml, content_type="text/xml")


# --------------------------------------------------------------------------------------
# staff inbox (platform admin only — this suite is INTERNAL)
# --------------------------------------------------------------------------------------

def _ticket(ticket_id) -> SupportTicket:
    t = SupportTicket.objects.filter(id=ticket_id).first()
    if not t:
        raise ApiError(404, "ticket_not_found", "Ticket not found.")
    return t


@api_route(methods=("GET",), auth="user", staff=True, rate="120/60")
def tickets_list(request):
    qs = SupportTicket.objects.all()
    for field in ("channel", "status"):
        val = request.GET.get(field)
        if val:
            qs = qs.filter(**{field: val})
    items = [{
        "id": str(t.id), "reference": t.reference, "channel": t.channel,
        "subject": t.subject, "status": t.status, "priority": t.priority,
        "intent": t.intent, "sentiment": t.sentiment, "ai_handled": t.ai_handled,
        "escalated": t.escalated, "requester_email": t.requester_email,
        "requester_phone": t.requester_phone,
        "handoff_status": t.handoff_status, "needs_human": t.needs_human,
        "last_activity_at": t.last_activity_at.isoformat(),
    } for t in qs[:200]]
    return JsonResponse({"items": items, "total": qs.count()})


@api_route(methods=("GET",), auth="user", staff=True, rate="120/60")
def ticket_detail(request, ticket_id):
    t = _ticket(ticket_id)
    return JsonResponse({
        "id": str(t.id), "reference": t.reference, "channel": t.channel,
        "subject": t.subject, "status": t.status, "priority": t.priority,
        "intent": t.intent, "sentiment": t.sentiment, "ai_handled": t.ai_handled,
        "escalated": t.escalated,
        "handoff": {
            "status": t.handoff_status, "reason": t.handoff_reason,
            "suggested_reply": t.suggested_reply,
            "claimed_by": str(t.handoff_by_id) if t.handoff_by_id else None,
        },
        "messages": [{
            "role": m.role, "channel": m.channel, "body": m.body,
            "created_at": m.created_at.isoformat(),
        } for m in t.messages.all()[:300]],
        "deliveries": [{
            "channel": d.channel, "provider": d.provider, "ok": d.ok,
            "destination": d.destination, "created_at": d.created_at.isoformat(),
        } for d in t.deliveries.all()[:100]],
    })


@api_route(methods=("POST",), auth="user", staff=True, rate="30/60")
def ticket_reply(request, ticket_id):
    """Operator manual reply through the unified sender."""
    t = _ticket(ticket_id)
    body = (request.json or {})
    text = str(body.get("text") or "").strip()
    if not text:
        raise ApiError(400, "invalid_body", "text is required.")
    channel = str(body.get("channel") or t.channel)
    intelligence.log_message(t, role="operator", channel=channel, body=text)
    if channel == "email":
        result = message_sender.send_email(t.requester_email, f"Re: {t.subject}", text)
    elif channel == "whatsapp":
        result = message_sender.send_whatsapp(t.requester_phone, text)
    elif channel == "sms":
        result = message_sender.send_sms(t.requester_phone, text)
    elif channel == "voice":
        result = bots.send_outbound_voice(to=t.requester_phone, script=text)
    else:
        result = {"ok": False, "detail": f"unknown channel {channel}"}
    intelligence.log_delivery(t, channel=channel, provider=str(result.get("provider") or ""),
                              destination=t.requester_email or t.requester_phone,
                              subject=t.subject, result=result)
    t.status = "waiting_customer"
    t.save(update_fields=["status", "updated_at"])
    return JsonResponse({"ok": result.get("ok", False), "detail": result.get("detail", "")})


@api_route(methods=("POST",), auth="user", staff=True, rate="60/60")
def ticket_state(request, ticket_id):
    t = _ticket(ticket_id)
    body = request.json or {}
    if body.get("status") in ("new", "in_progress", "waiting_customer", "resolved", "escalated"):
        t.status = body["status"]
    if body.get("priority") in ("low", "normal", "high", "urgent"):
        t.priority = body["priority"]
    if "assign" in body:
        from apps.accounts.models import User

        t.assigned_operator = User.objects.filter(id=body["assign"]).first()
    t.save()
    return JsonResponse({"id": str(t.id), "status": t.status, "priority": t.priority})


# --------------------------------------------------------------------------------------
# AI → human handoff — the one-inbox takeover flow
# --------------------------------------------------------------------------------------

@api_route(methods=("GET",), auth="user", staff=True, rate="120/60")
def handoff_queue(request):
    """Flagged tickets awaiting a human, oldest activity first, suggestions
    attached so the operator can one-tap-send."""
    qs = SupportTicket.objects.filter(handoff_status="flagged").order_by("last_activity_at")
    return JsonResponse({"items": [{
        "id": str(t.id), "reference": t.reference, "channel": t.channel,
        "subject": t.subject, "priority": t.priority, "sentiment": t.sentiment,
        "reason": t.handoff_reason, "suggested_reply": t.suggested_reply,
        "requester": t.requester_email or t.requester_phone,
        "last_activity_at": t.last_activity_at.isoformat(),
    } for t in qs[:100]], "total": qs.count()})


@api_route(methods=("POST",), auth="user", staff=True, rate="60/60")
def handoff_claim(request, ticket_id):
    """Claim the ticket (stops bot auto-replies on this thread)."""
    from apps.accounts.models import User

    t = _ticket(ticket_id)
    operator = User.objects.filter(id=request.auth.user_id).first()
    t.handoff_status = "claimed"
    t.needs_human = True
    t.handoff_by = operator
    t.handoff_claimed_at = aether_utils.utcnow()
    t.assigned_operator = operator or t.assigned_operator
    t.status = "in_progress"
    t.save(update_fields=["handoff_status", "needs_human", "handoff_by", "handoff_claimed_at",
                          "assigned_operator", "status", "updated_at"])
    return JsonResponse({"ok": True, "status": t.handoff_status})


@api_route(methods=("POST",), auth="user", staff=True, rate="30/60")
def handoff_suggest(request, ticket_id):
    """(Re)generate the AI suggested reply for one-tap send."""
    t = _ticket(ticket_id)
    reply = intelligence.refresh_suggestion(t)
    return JsonResponse({"suggested_reply": reply})


@api_route(methods=("POST",), auth="user", staff=True, rate="30/60")
def handoff_send(request, ticket_id):
    """One-tap send: deliver the (optionally edited) suggested reply through
    the same channel, then resolve the handoff."""
    t = _ticket(ticket_id)
    body = request.json or {}
    text = str(body.get("text") or t.suggested_reply or "").strip()
    if not text:
        raise ApiError(400, "nothing_to_send", "No suggested reply and no text provided.")
    intelligence.log_message(t, role="operator", channel=t.channel, body=text)
    if t.channel == "whatsapp":
        result = message_sender.send_whatsapp(t.requester_phone, text)
    elif t.channel == "voice":
        result = bots.send_outbound_voice(to=t.requester_phone, script=text)
    else:
        result = message_sender.send_email(t.requester_email, f"Re: {t.subject}", text)
    intelligence.log_delivery(t, channel=t.channel, provider=str(result.get("provider") or ""),
                              destination=t.requester_email or t.requester_phone,
                              subject=t.subject, result=result)
    t.handoff_status = "resolved"
    t.needs_human = False
    t.status = "resolved"
    t.ai_handled = False
    t.save(update_fields=["handoff_status", "needs_human", "status", "ai_handled", "updated_at"])
    return JsonResponse({"ok": result.get("ok", False), "detail": result.get("detail", "")})
