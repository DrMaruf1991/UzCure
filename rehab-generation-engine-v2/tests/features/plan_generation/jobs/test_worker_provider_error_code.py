"""Raw provider failures at the worker boundary carry the upstream code.

Live job c0d0fb5b: the complexity profiler surfaced Anthropic's
credit-balance 400 (BadRequestError) untyped, and the job was marked
UNEXPECTED_ERROR. Provider health/account/quota failures must always map to
LLM_UPSTREAM_ERROR regardless of which stage leaked them.
"""

from app.services.llm_error_classifier import (
    ProviderFailureKind,
    classify_provider_failure,
)


class _FakeBadRequestError(Exception):
    """Shape-compatible with the SDK error the live job leaked."""

    status_code = 400
    body = {
        "type": "error",
        "error": {
            "type": "invalid_request_error",
            "message": (
                "Your credit balance is too low to access the Anthropic API. "
                "Please go to Plans & Billing to upgrade or purchase credits."
            ),
        },
    }


def test_credit_balance_400_classifies_as_account_unavailable():
    disp = classify_provider_failure(_FakeBadRequestError())
    assert disp.kind is ProviderFailureKind.ACCOUNT_UNAVAILABLE
    assert disp.failover is True


def test_worker_maps_provider_kinds_to_upstream_code():
    # Mirror the worker's mapping set exactly: these three kinds become
    # LLM_UPSTREAM_ERROR; REQUEST_INVALID and UNKNOWN stay UNEXPECTED_ERROR.
    upstream = {
        ProviderFailureKind.ACCOUNT_UNAVAILABLE,
        ProviderFailureKind.TRANSIENT_UNAVAILABLE,
        ProviderFailureKind.CAPABILITY_UNAVAILABLE,
    }
    assert classify_provider_failure(_FakeBadRequestError()).kind in upstream

    class _Weird(Exception):
        status_code = 422

    assert classify_provider_failure(_Weird()).kind not in upstream
