"""LLM spend must be attributable to the right vendor, at the right rates.

THE DEFECTS THIS PINS
---------------------
Both found in production `llm_usage_logs` on 2026-07-26, while auditing which
model to standardise on — i.e. while making exactly the decision these numbers
drive.

1. `deepseek-chat` was logged under provider="unknown". `_provider_for_model`
   had branches for claude/gpt/gemini and none for deepseek, so its spend could
   not be attributed to a vendor at all.

2. DeepSeek billed at OpenAI's rates. `DeepSeekLLMProvider` reuses OpenAI's
   `call_with_tool` by subclassing, and that path called a MODULE-LEVEL
   `_estimate_cost` bound to OpenAI's table. DeepSeek's own pricing table
   existed in deepseek_provider.py and was never reached — a fix that shipped
   and was not wired.

   Measured: one live call (47,637 in / 15,296 out) logged $0.5441. OpenAI rates
   (5.00, 20.00) produce exactly that. DeepSeek's (0.27, 1.10) produce $0.0297 —
   an 18x overstatement, enough to make the cheapest model in the chain look
   like the most expensive and send a provider decision the wrong way.
"""

from __future__ import annotations



def test_provider_attribution_covers_every_configured_vendor():
    """Cost telemetry is worthless if spend lands under "unknown".

    Verified in production 2026-07-26: llm_usage_logs held a `deepseek-chat` row
    under provider="unknown", because _provider_for_model had no deepseek branch.
    Its spend could not be attributed to a vendor, which is precisely the number
    a provider decision is made on.

    DeepSeek must be matched BEFORE openai: it is served over an
    OpenAI-compatible client, so a looser rule would file it as OpenAI — worse
    than "unknown", because it would be silently wrong instead of visibly absent.
    """
    from app.features.plan_generation.jobs.worker import _provider_for_model

    assert _provider_for_model("deepseek-chat") == "deepseek"
    assert _provider_for_model("deepseek-reasoner") == "deepseek"
    assert _provider_for_model("claude-opus-4-8") == "anthropic"
    assert _provider_for_model("gpt-5.5") == "openai"
    assert _provider_for_model("gemini-2.5-pro") == "gemini"
    assert _provider_for_model("") == "unknown"


# `test_each_provider_bills_at_its_own_rates` was DELETED with the provider on
# 2026-07-27 (owner decision, see test_deepseek_is_removed.py). It compared
# DeepSeek's pricing table against OpenAI's, and both the table and the module
# are gone.
#
# The defect it pinned does NOT come back: nothing can bill at DeepSeek rates
# because nothing can construct a DeepSeek provider. Historical `llm_usage_logs`
# rows keep the cost figures already stored on them; no live code re-prices them.
#
# The attribution half below is KEPT deliberately — see its docstring.
