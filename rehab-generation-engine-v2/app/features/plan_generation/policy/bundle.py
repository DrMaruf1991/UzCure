"""The versioned policy bundle: clinical meaning as DATA, never as code.

WHY THIS EXISTS. Clinical policy was scattered through orchestration code as
`if` statements, constants and inline lists: which facts are required, what
counts as acute danger, which field may reach a provider, how fresh evidence
must be. Every one of those is a clinical decision that a clinician must own,
version and be able to roll back — and none of them belongs in a Python branch
that only an engineer can change and no clinician ever signed.

So this module holds no clinical content of its own. It defines the SHAPE of a
bundle, loads one from a controlled source, validates it, and hashes it. The
diagnoses, thresholds, danger categories, field classifications, language
requirements and registry rules all arrive as data, carrying who approved them
and when they take effect.

The orchestration code that consumes this stays generic. It evaluates rules
like REQUIRED_FACT_MISSING and ACUTE_SIGNAL_PRESENT; what a required fact IS,
and what an acute signal MEANS, comes from here.

A bundle is immutable once loaded. Changing policy means publishing a new
version with a new hash, a clinician identity and an effective date, which the
history keeps — so a decision made last month can still be explained by the
policy that was in force when it was made.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, fields
from datetime import date, datetime
from types import MappingProxyType
from typing import Any, Iterable, Mapping

from app.features.plan_generation.domain.fact_categories import FACT_CATEGORIES

BUNDLE_SCHEMA_VERSION = "rehab-policy-bundle/1.0.0"

# The field classifications a privacy engine can act on. This is a VOCABULARY,
# not a policy: which classification each field carries, and which the
# configured provider may receive, are both bundle data.
FIELD_CLASSIFICATIONS: tuple[str, ...] = (
    "DIRECT_IDENTIFIER",
    "QUASI_IDENTIFIER",
    "CLINICAL_REQUIRED",
    "CLINICAL_OPTIONAL",
    "PROHIBITED_FOR_PROVIDER",
    "UNKNOWN_CLASSIFICATION",
)

# The dispositions the policy engine can reach. Ordered by severity: a later
# entry can never be replaced by an earlier one.
DISPOSITIONS: tuple[str, ...] = ("PROCEED", "HOLD", "BLOCK")

# The generic rule identities the engine evaluates. Each one's clinical meaning
# lives in the bundle.
RULE_KINDS: tuple[str, ...] = (
    "REQUIRED_FACT_MISSING",
    "FACT_CONTRADICTION",
    "ACUTE_SIGNAL_PRESENT",
    "PRIVACY_FIELD_NOT_ALLOWED",
    "EVIDENCE_NOT_VERIFIED",
    "REGISTRY_ID_INVALID",
    # Disclosure kinds: recorded for the doctor, never a disposition.
    "FACT_SUPERSEDED_BY_CLINICIAN",
    "FACT_INTERNALLY_INCONSISTENT_SOURCE",
    "PRIVACY_FIELD_QUARANTINED",
    "MODEL_PROPOSED_DISPOSITION",
)


class PolicyBundleError(ValueError):
    """A bundle that cannot be trusted. Loading fails closed."""


# The keys `acute_disposition_rules` may name besides a taxonomy rule id: the
# generic rule kinds the engine grades from that table (engine.evaluate). A key
# nothing reads used to load, hash and do nothing, so a misspelt one silently
# left its rule at the engine's default (C8-2, C8-12).
GRADED_RULE_KEYS: frozenset[str] = frozenset(
    {
        "UNKNOWN_RULE_ID",
        "REQUIRED_FACT_MISSING",
        "FACT_CONTRADICTION",
        "PRIVACY_FIELD_NOT_ALLOWED",
    }
)
# Two keys every signed bundle so far names, which grade NO job disposition
# (ledger C8-4). Citation and registry membership is decided per claim where the
# citations exist (pipeline/admission._admit_statements) and per exercise (owner
# decision V2-N1): a refused citation or registry id is withheld from the plan
# and disclosed, and the job goes on, whatever value the bundle states. The
# engine graded them only from inputs its one production caller never supplied,
# so they never changed a disposition. Accepted so signed bundles keep loading;
# validated like every key; a bundle revision drops them.
PER_CLAIM_RULE_KEYS: frozenset[str] = frozenset({"EVIDENCE_NOT_VERIFIED", "REGISTRY_ID_INVALID"})
_TAXONOMY_ROW_KEYS = frozenset(
    {"rule_id", "label", "disposition", "uncertain_disposition", "requires_facts"}
)
_PROVIDER_ROW_KEYS = frozenset({"provider", "allowed_classifications", "allow_direct_identifiers"})


def _frozen(value: Any) -> Any:
    """A read-only deep copy: mappings become proxies, lists tuples (C8-12).

    The bundle is a frozen dataclass, but its mappings were plain dicts, so a
    caller could change a disposition after the hash was taken and the engine
    would grade by a policy nobody signed. Hashing is unchanged: the canonical
    payload renders proxies as objects and tuples as arrays, as before.
    """
    if isinstance(value, Mapping):
        return MappingProxyType({str(k): _frozen(v) for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_frozen(v) for v in value)
    return value


def _unknown_keys(where: str, row: Mapping[str, Any], allowed: Iterable[str]) -> None:
    allowed = set(allowed)
    unknown = sorted(str(key) for key in row if str(key) not in allowed)
    if unknown:
        raise PolicyBundleError(
            f"{where}: unknown key(s) {unknown}; a key the loader does not read would be "
            "signed and have no effect"
        )


def _required_fact_codes(values: Any) -> tuple[str, ...]:
    """Required patient facts are fact category CODES, checked at load.

    evaluate_required_facts compares them with the categories of the facts
    layer 1 returned, which are codes (fact_categories.py). A required fact
    that is not a code could never be present, so every case would be held
    for a fact nobody can supply, and nothing would say why.
    """
    codes = tuple(str(value) for value in (values or ()))
    unknown = sorted(set(codes) - set(FACT_CATEGORIES))
    if unknown:
        raise PolicyBundleError(
            f"required_patient_facts: {unknown} are not fact category codes (fact_categories.py)"
        )
    return codes


@dataclass(frozen=True)
class AcuteDangerCategory:
    """One clinician-approved danger category, as data.

    `rule_id` is what the model cites and the engine matches on; `disposition`
    is what the POLICY says must happen when the signal is present, and no
    model output can soften it. `uncertain_disposition` is what happens when
    the signal cannot be resolved — the bundle decides whether uncertainty is a
    hold, because that is a clinical judgement.
    """

    rule_id: str
    label: str
    disposition: str
    uncertain_disposition: str
    requires_facts: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        for value, name in (
            (self.disposition, "disposition"),
            (self.uncertain_disposition, "uncertain_disposition"),
        ):
            if value not in DISPOSITIONS:
                raise PolicyBundleError(
                    f"{self.rule_id}: {name} {value!r} is not one of {DISPOSITIONS}"
                )
        # The facts a category depends on are fact category CODES, like
        # required_patient_facts; they were never checked (C8-12).
        _required_fact_codes(self.requires_facts)


@dataclass(frozen=True)
class ProviderPrivacyPolicy:
    """What ONE configured provider may receive, as data."""

    provider: str
    allowed_classifications: frozenset[str]
    allow_direct_identifiers: bool = False

    def __post_init__(self) -> None:
        unknown = self.allowed_classifications - set(FIELD_CLASSIFICATIONS)
        if unknown:
            raise PolicyBundleError(f"{self.provider}: unknown classification(s) {sorted(unknown)}")
        if "UNKNOWN_CLASSIFICATION" in self.allowed_classifications:
            raise PolicyBundleError(
                f"{self.provider}: UNKNOWN_CLASSIFICATION can never be allowed — "
                "a field nobody classified must not reach a provider"
            )
        if "PROHIBITED_FOR_PROVIDER" in self.allowed_classifications:
            raise PolicyBundleError(
                f"{self.provider}: a prohibited classification cannot be allowed"
            )
        if (
            "DIRECT_IDENTIFIER" in self.allowed_classifications
            and not self.allow_direct_identifiers
        ):
            raise PolicyBundleError(
                f"{self.provider}: direct identifiers require an explicit "
                "allow_direct_identifiers policy decision"
            )


@dataclass(frozen=True)
class VersionedPolicyBundle:
    """Everything clinical, versioned, hashed and attributable."""

    policy_version: str
    effective_date: date
    approved_by: str
    schema_version: str = BUNDLE_SCHEMA_VERSION

    authorization_policy_refs: tuple[str, ...] = ()
    provider_privacy_policies: tuple[ProviderPrivacyPolicy, ...] = ()
    allowed_field_classifications: tuple[str, ...] = FIELD_CLASSIFICATIONS
    field_classification_map: Mapping[str, str] = field(default_factory=dict)

    required_patient_facts: tuple[str, ...] = ()
    contradiction_policy: Mapping[str, str] = field(default_factory=dict)

    acute_danger_taxonomy: tuple[AcuteDangerCategory, ...] = ()
    acute_disposition_rules: Mapping[str, str] = field(default_factory=dict)

    evidence_source_requirements: Mapping[str, Any] = field(default_factory=dict)
    population_applicability_requirements: Mapping[str, Any] = field(default_factory=dict)
    retraction_freshness_requirements: Mapping[str, Any] = field(default_factory=dict)

    exercise_registry_rules: Mapping[str, Any] = field(default_factory=dict)
    language_requirements: Mapping[str, Any] = field(default_factory=dict)
    provenance_requirements: Mapping[str, Any] = field(default_factory=dict)
    doctor_edit_requirements: Mapping[str, Any] = field(default_factory=dict)
    delivery_signoff_requirements: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.policy_version.strip():
            raise PolicyBundleError("policy_version is required")
        if not self.approved_by.strip():
            raise PolicyBundleError(
                "approved_by is required: a clinical policy with no approver identity "
                "is an engineering change wearing a clinician's authority"
            )
        if self.schema_version != BUNDLE_SCHEMA_VERSION:
            raise PolicyBundleError(
                f"schema_version {self.schema_version!r} is not {BUNDLE_SCHEMA_VERSION!r}"
            )
        seen: set[str] = set()
        for category in self.acute_danger_taxonomy:
            if category.rule_id in seen:
                raise PolicyBundleError(f"duplicate acute rule id {category.rule_id!r}")
            seen.add(category.rule_id)
        for rule_id, disposition in self.acute_disposition_rules.items():
            if disposition not in DISPOSITIONS:
                raise PolicyBundleError(
                    f"{rule_id}: disposition {disposition!r} is not one of {DISPOSITIONS}"
                )
            if rule_id == "PRIVACY_FIELD_NOT_ALLOWED" and disposition != "BLOCK":
                raise PolicyBundleError(
                    "PRIVACY_FIELD_NOT_ALLOWED must map to BLOCK — a policy that lets a "
                    f"disallowed field reach the model is not a privacy policy (got {disposition!r})"
                )
        for field_name, classification in self.field_classification_map.items():
            if classification not in FIELD_CLASSIFICATIONS:
                raise PolicyBundleError(
                    f"field {field_name!r}: classification {classification!r} is not in the vocabulary"
                )
        unknown_classes = sorted(set(self.allowed_field_classifications) - set(FIELD_CLASSIFICATIONS))
        if unknown_classes:
            raise PolicyBundleError(
                f"allowed_field_classifications: {unknown_classes} are not in the vocabulary"
            )
        ungraded = sorted(
            set(self.acute_disposition_rules) - GRADED_RULE_KEYS - PER_CLAIM_RULE_KEYS - seen
        )
        if ungraded:
            raise PolicyBundleError(
                f"acute_disposition_rules: {ungraded} name neither a graded rule kind "
                f"{sorted(GRADED_RULE_KEYS)} nor an acute taxonomy rule id"
            )
        # Immutable once validated: what is hashed is what is graded (C8-12).
        for spec in fields(self):
            value = getattr(self, spec.name)
            if isinstance(value, (Mapping, list)):
                object.__setattr__(self, spec.name, _frozen(value))
        # Health, approval checks and generation must accept the same executable
        # contract. Waiting until pipeline construction lets invalid policy
        # configuration report as valid before every generation rejects it.
        from .execution_contract import ExecutionContract

        ExecutionContract.from_bundle(self)

    # ── identity ──────────────────────────────────────────────────────────
    def canonical_payload(self) -> dict[str, Any]:
        """The bundle as plain data, ordered, for hashing and for the record."""

        def plain(value: Any) -> Any:
            if isinstance(value, (frozenset, set)):
                return sorted(value)
            if isinstance(value, tuple):
                return [plain(v) for v in value]
            if isinstance(value, (AcuteDangerCategory, ProviderPrivacyPolicy)):
                return {k: plain(v) for k, v in sorted(vars(value).items())}
            if isinstance(value, Mapping):
                return {k: plain(v) for k, v in sorted(value.items())}
            if isinstance(value, (date, datetime)):
                return value.isoformat()
            return value

        return {k: plain(v) for k, v in sorted(vars(self).items())}

    def policy_hash(self) -> str:
        """Digital integrity: the same policy always hashes the same."""
        payload = json.dumps(self.canonical_payload(), sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    # ── the questions a generic engine asks ───────────────────────────────
    def classification_of(self, field_name: str) -> str:
        """A field nobody classified is UNKNOWN, never assumed harmless."""
        return self.field_classification_map.get(field_name, "UNKNOWN_CLASSIFICATION")

    def privacy_policy_for(self, provider: str) -> ProviderPrivacyPolicy | None:
        for policy in self.provider_privacy_policies:
            if policy.provider == provider:
                return policy
        return None

    def acute_category(self, rule_id: str) -> AcuteDangerCategory | None:
        for category in self.acute_danger_taxonomy:
            if category.rule_id == rule_id:
                return category
        return None

    def disposition_for(self, rule_id: str, *, resolved: bool) -> str:
        """What the POLICY requires for this rule. Not negotiable by a model."""
        category = self.acute_category(rule_id)
        if category is None:
            # An unknown rule id cannot be graded, so it cannot be waved
            # through: the bundle's own override table decides, and its default
            # is the safest disposition it declares.
            return self.acute_disposition_rules.get("UNKNOWN_RULE_ID", "HOLD")
        override = self.acute_disposition_rules.get(rule_id)
        if override:
            return override
        return category.disposition if resolved else category.uncertain_disposition


@dataclass(frozen=True)
class BundleRecord:
    """One published version, with its history metadata."""

    bundle: VersionedPolicyBundle
    policy_hash: str
    published_at: datetime
    superseded_by: str | None = None


def validate_bundle_payload(payload: Mapping[str, Any]) -> None:
    """Schema validation before anything is built. Fails closed, by name."""
    missing = [
        key
        for key in ("policy_version", "effective_date", "approved_by", "schema_version")
        if not str(payload.get(key) or "").strip()
    ]
    if missing:
        raise PolicyBundleError(f"bundle is missing required field(s): {missing}")
    if payload.get("schema_version") != BUNDLE_SCHEMA_VERSION:
        raise PolicyBundleError(
            f"bundle schema_version {payload.get('schema_version')!r} is not {BUNDLE_SCHEMA_VERSION!r}"
        )


def _dispositions(name: str, payload: Any) -> dict[str, str]:
    """A mapping whose every value must be one of DISPOSITIONS."""
    rows = dict(payload or {})
    for key, value in rows.items():
        if str(value) not in DISPOSITIONS:
            raise PolicyBundleError(f"{name}.{key} {value!r} is not one of {DISPOSITIONS}")
    return {str(k): str(v) for k, v in rows.items()}


def bundle_from_payload(payload: Mapping[str, Any]) -> VersionedPolicyBundle:
    """Build a bundle from controlled data (a database row or signed config).

    Every clinical value comes from `payload`. This function contributes none.
    """
    validate_bundle_payload(payload)
    # Every key is read or refused (C8-12). The loader used to drop an unknown
    # key, outside the hash, so a misspelt clinical key ("retraction_freshness_
    # requirement") disabled its requirement with no error. A key that begins
    # with "_" is a signer's annotation: never read, and named by
    # scripts/policy_bundle_hash.py as outside the hash.
    _unknown_keys(
        "bundle",
        {key: None for key in payload if not str(key).startswith("_")},
        (spec.name for spec in fields(VersionedPolicyBundle)),
    )
    for row in payload.get("acute_danger_taxonomy") or ():
        _unknown_keys(f"acute_danger_taxonomy[{row.get('rule_id')!r}]", row, _TAXONOMY_ROW_KEYS)
    for row in payload.get("provider_privacy_policies") or ():
        _unknown_keys(f"provider_privacy_policies[{row.get('provider')!r}]", row, _PROVIDER_ROW_KEYS)
    effective = payload["effective_date"]
    if isinstance(effective, str):
        effective = date.fromisoformat(effective)
    return VersionedPolicyBundle(
        policy_version=str(payload["policy_version"]),
        effective_date=effective,
        approved_by=str(payload["approved_by"]),
        schema_version=str(payload["schema_version"]),
        authorization_policy_refs=tuple(payload.get("authorization_policy_refs") or ()),
        provider_privacy_policies=tuple(
            ProviderPrivacyPolicy(
                provider=str(row["provider"]),
                allowed_classifications=frozenset(row.get("allowed_classifications") or ()),
                allow_direct_identifiers=bool(row.get("allow_direct_identifiers")),
            )
            for row in payload.get("provider_privacy_policies") or ()
        ),
        allowed_field_classifications=tuple(
            payload.get("allowed_field_classifications") or FIELD_CLASSIFICATIONS
        ),
        field_classification_map=dict(payload.get("field_classification_map") or {}),
        required_patient_facts=_required_fact_codes(payload.get("required_patient_facts")),
        # EVERY VALUE IS A DISPOSITION, CHECKED AT LOAD. A typo here used to
        # travel silently to `stricter`, which turns anything it does not
        # recognise into HOLD — so a misspelt "PROCEDE" read as the strictest
        # possible setting and nothing said why.
        contradiction_policy=_dispositions(
            "contradiction_policy", payload.get("contradiction_policy")
        ),
        acute_danger_taxonomy=tuple(
            AcuteDangerCategory(
                rule_id=str(row["rule_id"]),
                label=str(row.get("label") or row["rule_id"]),
                disposition=str(row["disposition"]),
                uncertain_disposition=str(row.get("uncertain_disposition") or row["disposition"]),
                requires_facts=tuple(row.get("requires_facts") or ()),
            )
            for row in payload.get("acute_danger_taxonomy") or ()
        ),
        acute_disposition_rules=dict(payload.get("acute_disposition_rules") or {}),
        evidence_source_requirements=dict(payload.get("evidence_source_requirements") or {}),
        population_applicability_requirements=dict(
            payload.get("population_applicability_requirements") or {}
        ),
        retraction_freshness_requirements=dict(
            payload.get("retraction_freshness_requirements") or {}
        ),
        exercise_registry_rules=dict(payload.get("exercise_registry_rules") or {}),
        language_requirements=dict(payload.get("language_requirements") or {}),
        provenance_requirements=dict(payload.get("provenance_requirements") or {}),
        doctor_edit_requirements=dict(payload.get("doctor_edit_requirements") or {}),
        delivery_signoff_requirements=dict(payload.get("delivery_signoff_requirements") or {}),
    )


def verify_bundle_integrity(bundle: VersionedPolicyBundle, expected_hash: str) -> None:
    """The published hash must match what was loaded, or the load fails."""
    actual = bundle.policy_hash()
    if actual != expected_hash:
        raise PolicyBundleError(
            f"policy bundle {bundle.policy_version!r} does not match its published hash "
            f"({actual[:12]} != {expected_hash[:12]}); it was altered after approval"
        )


def select_effective(records: Iterable[BundleRecord], *, on: date) -> BundleRecord:
    """The version in force on a date, so a past decision stays explainable."""
    eligible = [r for r in records if r.bundle.effective_date <= on]
    if not eligible:
        raise PolicyBundleError(f"no policy bundle is effective on {on.isoformat()}")
    return max(eligible, key=lambda r: (r.bundle.effective_date, r.published_at))
