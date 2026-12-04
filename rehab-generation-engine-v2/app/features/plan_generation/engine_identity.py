"""The plan-generation engine's identity, as its clinical-ledger rows record it.

One source for every row the engine writes: a plan (`rehab_plans.engine_version`) and a failed generation
(`ai_audit_logs.engine_version`) name the same engine. Both columns are String(20). The LLM call contract it ran
under is `CONTRACT_VERSION` below. `app/core/manifest.ENGINE_VERSION` is the host API's
version, not this engine's (ledger E2-9).
"""

ENGINE_VERSION = "v2"

# The three-call LLM contract the engine runs (re-exported by application.llm_functions). Kept here so a writer
# that only records identity (jobs/failure_audit) never imports the call contract itself: the failure-policy
# surface stays reachable only from the declared candidate path (test_agentG_failure_injection).
CONTRACT_VERSION = "rehab-llm-functions/2.3.0"
