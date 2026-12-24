"""ICS helpers — the pure builders live in aether_shared.ics (shared with the
FastAPI engine); this module re-exports them for Django callers."""
from aether_shared.ics import (  # noqa: F401 — re-exports
    booking_ics,
    feed_ics,
    google_calendar_deep_link,
    ics_attachment,
)
