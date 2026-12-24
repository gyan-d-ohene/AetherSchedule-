"""Stub scheduling engine for sandbox AI smoke tests — implements the exact
HTTP contract the Django backend expects (core.engine_client):

  GET  /api/v1/sched/slots?event_type_id=...&from=...&to=...
  POST /api/v1/sched/bookings
  POST /api/v1/sched/bookings/<id>/cancel
  POST /api/v1/sched/recommendations
"""
import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

app = FastAPI()
BOOKINGS = {}


@app.get("/api/v1/sched/healthz")
def healthz():
    return {"status": "ok"}


@app.get("/api/v1/sched/slots")
def slots(request: Request):
    q = request.query_params
    event_type_id = q.get("event_type_id", "")
    base = [
        {"start": "2026-12-26T09:00:00Z", "end": "2026-12-26T09:45:00Z", "score": 0.95},
        {"start": "2026-12-26T11:00:00Z", "end": "2026-12-26T11:45:00Z", "score": 0.9},
        {"start": "2026-12-27T14:00:00Z", "end": "2026-12-27T14:45:00Z", "score": 0.85},
    ]
    return {"available": base, "event_type_id": event_type_id}


@app.post("/api/v1/sched/bookings")
async def create_booking(request: Request):
    body = await request.json()
    booking_id = str(uuid.uuid4())
    et = body.get("event_type_id", "")
    start = body.get("start", "")
    # reject obviously past starts to exercise the error path
    if "2020" in start:
        return JSONResponse({"error": {"code": "slot_taken", "message": "That slot is already taken."}},
                            status_code=409)
    row = {
        "id": booking_id, "event_type_id": et, "start": start,
        "status": "confirmed", "attendee": body.get("attendee", {}),
        "duration_minutes": body.get("duration_minutes") or 45,
    }
    BOOKINGS[booking_id] = row
    return row


@app.post("/api/v1/sched/bookings/{booking_id}/cancel")
async def cancel_booking(booking_id: str):
    if booking_id not in BOOKINGS:
        return JSONResponse({"error": {"code": "not_found", "message": "Booking not found."}},
                            status_code=404)
    BOOKINGS[booking_id]["status"] = "cancelled"
    return {"id": booking_id, "status": "cancelled"}


@app.post("/api/v1/sched/recommendations")
async def recommendations(request: Request):
    body = await request.json()
    return {"recommendations": [
        {"start": "2026-12-26T09:00:00Z", "end": "2026-12-26T09:45:00Z", "score": 0.97},
        {"start": "2026-12-26T11:00:00Z", "end": "2026-12-26T11:45:00Z", "score": 0.9},
    ]}
