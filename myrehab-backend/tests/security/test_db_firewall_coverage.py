"""The firewall-coverage gate must catch the state production was actually in.

The pre-fix snapshot below is real, captured 2026-07-22 before the change: the
App Service had 32 possible outbound IPs, the server had 31 explicit rules plus
two `0.0.0.0 -> 0.0.0.0` grants, and `51.12.73.225` was covered by nothing but
the wildcard.

That is why these tests are written against that snapshot rather than against
invented ranges. A gate proved only on tidy fixtures is a gate that has never
been shown to catch the thing it exists for.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ops"))

from check_db_firewall_coverage import (  # noqa: E402
    MAX_REASONABLE_RULE_SIZE,
    Rule,
    covers,
    overly_broad,
    uncovered,
)

# The 32 real App Service outbound addresses, abbreviated to the three /24s that
# matter plus the one that was missing.
OUTBOUND = [f"51.12.73.{n}" for n in (10, 41, 77, 120, 199, 225)]

# 31 explicit single-address rules -> every outbound IP EXCEPT .225.
EXPLICIT_BEFORE = [
    Rule(f"appsvc-out-{i}", ip, ip)
    for i, ip in enumerate(OUTBOUND[:-1])
]

WILDCARD = [
    Rule("allow-azure", "0.0.0.0", "0.0.0.0"),
    Rule("AllowAllAzureServicesAndResourcesWithinAzureIps_2026-7-2_7-36-22", "0.0.0.0", "0.0.0.0"),
]


# ── the state production was in ─────────────────────────────────────────────


def test_detects_the_gap_the_wildcard_was_hiding():
    """THE reproduction. With both wildcards present the server looked fine, but
    explicit coverage was short by one address."""
    gaps = uncovered(OUTBOUND, EXPLICIT_BEFORE + WILDCARD)
    assert gaps == ["51.12.73.225"], "the gate must see past the wildcard"


def test_deleting_the_wildcards_without_fixing_coverage_is_an_outage():
    """What would have happened had the rules been removed as 'cleanup'."""
    gaps = uncovered(OUTBOUND, EXPLICIT_BEFORE)
    assert "51.12.73.225" in gaps


def test_the_applied_fix_closes_the_gap():
    after = EXPLICIT_BEFORE + [Rule("appsvc-out-31", "51.12.73.225", "51.12.73.225")]
    assert uncovered(OUTBOUND, after) == []
    assert overly_broad(after) == []


# ── broad-rule detection ────────────────────────────────────────────────────


def test_the_allow_all_sentinel_is_flagged_despite_looking_tiny():
    """`0.0.0.0 -> 0.0.0.0` has size 1. Judged by range width it is the
    narrowest rule on the server; it is in fact the widest."""
    assert Rule("allow-azure", "0.0.0.0", "0.0.0.0").size == 1
    flagged = overly_broad(WILDCARD)
    assert len(flagged) == 2
    assert all("ANY Azure tenant" in why for _, why in flagged)


def test_a_wide_explicit_range_is_flagged_too():
    # Closing only the 0.0.0.0 shape would let the same exposure back in as
    # 0.0.0.0 -> 255.255.255.255.
    wide = Rule("oops", "0.0.0.1", "255.255.255.255")
    assert len(overly_broad([wide])) == 1


def test_a_normal_single_host_rule_is_not_flagged():
    assert overly_broad([Rule("appsvc-out-0", "51.12.73.10", "51.12.73.10")]) == []


def test_the_breadth_threshold_is_enforced_at_the_boundary():
    lo = "10.0.0.0"
    ok = Rule("ok", lo, f"10.0.0.{MAX_REASONABLE_RULE_SIZE - 1}")
    assert ok.size == MAX_REASONABLE_RULE_SIZE
    assert overly_broad([ok]) == []
    assert len(overly_broad([Rule("big", lo, f"10.0.1.{0}")])) == 1


# ── the comparison itself ───────────────────────────────────────────────────


def test_addresses_compare_numerically_not_lexically():
    """Lexically "51.12.73.225" sorts BELOW "51.12.73.9" (because "2" < "9"), so
    a string-compared range ending at .254 would exclude .9 — reporting a
    covered address as uncovered. A false alarm teaches you to ignore the gate,
    which is how a real gap gets waved through later."""
    r = Rule("range", "51.12.73.1", "51.12.73.254")
    assert covers(r, "51.12.73.225") is True
    assert covers(r, "51.12.73.9") is True
    assert "51.12.73.9" > "51.12.73.254"  # the trap, spelled out


@pytest.mark.parametrize("ip", ["51.12.73.0", "51.12.73.255"])
def test_range_edges_are_inclusive(ip):
    assert covers(Rule("r", "51.12.73.0", "51.12.73.255"), ip) is True


def test_malformed_input_does_not_claim_coverage():
    """A garbled rule must fail CLOSED — reported as not covering — so the gate
    errs toward "add a rule", never toward silent unreachability."""
    assert covers(Rule("bad", "not-an-ip", "also-not"), "51.12.73.10") is False
    assert covers(Rule("r", "51.12.73.0", "51.12.73.255"), "nonsense") is False
    assert uncovered(["51.12.73.10"], [Rule("bad", "x", "y")]) == ["51.12.73.10"]


def test_ipv6_style_input_is_not_silently_treated_as_covered():
    assert covers(Rule("r", "0.0.0.0", "255.255.255.255"), "::1") is False
