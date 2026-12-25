"""Lead Scout — the Hunter.

Discovers, enriches and qualifies sales leads from inbound signals and
external sources, then hands warm candidates to apps.customer_close (the
Sales Psychologist) for orchestration.

Design rules:
  * Modular degradation — every OSS integration (Tavily, OpenDeepSearch,
    Firecrawl, NAPALM/Inspyder social harvesters) is an adapter. If one
    adapter is unavailable (no API key, package missing, provider outage)
    the pipeline continues with the next one and the rest of the system
    (psych engine, drafting, voice) is unaffected.
  * Admin-only surface — every API route is staff=True (IsPlatformAdmin).
  * Everything discovered is persisted (ScoutRun/ScoutSignal/CC_Lead) so the
    whole funnel is auditable from the Django admin.
"""
