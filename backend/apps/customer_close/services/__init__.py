"""Customer Close services package.

Re-exports the shared DeepSeek core helpers (core.py) so callers can keep
using ``services.run_research``, ``services.vault_ingest`` etc. The heavy
capability modules (drafting, psych_profile, persuasion, vault_access,
voice_engine, orchestrator, operator_sdk) are lazily loaded by registry.py.
"""
from apps.customer_close.services.core import (  # noqa: F401
    CONTEXT_TOKEN_CAP,
    _reasoner_turn,
    _record_run,
    close_readiness,
    run_hunt,
    run_negotiation,
    run_research,
    vault_ingest,
    vault_retrieve,
    voice_script,
)
