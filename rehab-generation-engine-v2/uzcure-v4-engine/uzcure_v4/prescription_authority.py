"""Interpret explicit registry withholding decisions without inventing clinical authority.

This gate applies to new prescriptions. Stored registry snapshots remain intact.
An ordinary dose receipt cannot clear an instruction or device safety hold.
"""
from __future__ import annotations
from copy import deepcopy
from fractions import Fraction
import re


# These dispositions concern a dimension, not eligibility of the entire activity.
# Unrecognized dispositions fail closed until their consumer semantics are defined.
DIMENSION_STATUSES = {
    "infant_rpe": {"withheld_inapplicable_infant_self_rating"},
    "rpe_min": {"withheld_inverted_lower_bound"},
    "rest": {"withheld_alias_conflict", "withheld_rest_authority_conflict"},
    "fitt_time": {"withheld_ambiguous_bare_number"},
    "behavioral_non_resistance_dose": {
        "withheld_inapplicable_resistance_template_on_behavioral_intervention"},
    "reps_vs_duration_scope": {"withheld_unit_scope_mismatch_duration_not_reps"},
    "frequency_localization": {"withheld_unparsed_complex_frequency_prose"},
    "volume_localization": {"withheld_unparsed_complex_volume_prose"},
    "context_profile_dosing": {"withheld_formula_origin_context_profiles"},
    "intensity_exertion": {"withheld_unverified_generated_numeric_rpe", "withheld_factory_intensity_targets"},
    "fitt_modality_template": {"withheld_factory_fitt_modality_attributes"},
    "factory_quantity_lineage": {"withheld_unproven_v5_bulk_quantities"},
    "factory_default_filler": {"withheld_factory_default_filler"},
    "progression_localization": {"withheld_generic_modality_progression_locale",
                                 "withheld_modality_fallback_progression_locale"},
    "progression_fallback": {"withheld_generated_en_modality_progression_fallback"},
    "hold_numeric": {"withheld_contradicted_numeric_hold_bounds"},
}

_SOURCE_CONTRACTS = {
    "context_profile_dosing": ("dimension_only_context_profiles", {
        "clinical_profile.fitt_vp.context_profiles"}),
    "intensity_exertion": ("dimension_only_exertion_scale", {
        "dosage_ranges.rpe_min", "dosage_ranges.rpe_max",
        "clinical_profile.fitt_vp.intensity.rpe_max",
        "clinical_profile.fitt_vp.intensity.perceived_exertion",
        "clinical_profile.fitt_vp.dosage_descriptions"}),
    "progression_localization": ("dimension_only_display_localization", {
        "clinical_profile.progression_regression.localized_progression." + locale
        for locale in ("ru", "uz-Latn", "uz-Cyrl")}),
    "progression_fallback": ("dimension_only_progression_authority", {
        "progression_criteria", "clinical_profile.fitt_vp.progression",
        "clinical_profile.progression_regression.objective_progression_criteria",
        "clinical_profile.progression_regression.localized_progression.en"}),
    "fitt_modality_template": ("dimension_only_fitt_metadata", {
        "clinical_profile.fitt_vp." + key for key in
        ("type", "tempo", "volume", "rest_between_reps_s", "rest_between_sets_s")
    } | {"dosage_ranges.rest_seconds"}),
    "factory_quantity_lineage": ("dimension_only_dosage_quantities", {
        "default_sets", "default_reps", "default_hold", "default_frequency", "dosage_ranges",
        "clinical_profile.fitt_vp.frequency", "clinical_profile.fitt_vp.time",
        "clinical_profile.fitt_vp.dosage_descriptions"}),
    "factory_default_filler": ("dimension_only_default_dosage", {
        "default_frequency", "dosage_ranges.frequency", "clinical_profile.fitt_vp.frequency",
        "default_hold", "clinical_profile.fitt_vp.time"}),
    "hold_numeric": ("dimension_only_hold_authority", {
        "default_hold", "dosage_ranges.hold_min", "dosage_ranges.hold_max",
        "dosage_ranges.hold_seconds", "clinical_profile.fitt_vp.dosage_descriptions"}),
}


def _supported_dimension(domain, marker) -> bool:
    if (not isinstance(marker, dict) or not isinstance(marker.get("status"), str)
            or marker["status"] not in DIMENSION_STATUSES.get(domain, set())):
        return False
    if domain in _SOURCE_CONTRACTS:
        scope, allowed = _SOURCE_CONTRACTS[domain]
        if domain == "intensity_exertion":
            if marker.get("scope") == "dimension_only_intensity_authority":
                scope = "dimension_only_intensity_authority"
                allowed = allowed | {"clinical_profile.fitt_vp.intensity.heart_rate_target"}
            elif marker["status"] != "withheld_unverified_generated_numeric_rpe":
                # The new status cannot masquerade as the narrower V9 contract.
                return False
        paths = marker.get("source_paths")
        if (marker.get("scope") != scope or not isinstance(paths, list) or not paths
                or not all(isinstance(path, str) for path in paths) or len(paths) != len(set(paths))):
            return False
        return (set(paths) <= allowed if domain in {"progression_localization", "progression_fallback",
                                                  "fitt_modality_template", "factory_default_filler",
                                                  "hold_numeric"}
                else set(paths) == allowed)
    if domain == "volume_localization":
        paths = marker.get("source_paths")
        volume_paths = {"default_sets", "default_reps", "clinical_profile.fitt_vp.dosage_descriptions"}
        return (marker.get("scope") == "dimension_only_display_localization"
                and isinstance(paths, list) and all(isinstance(path, str) for path in paths)
                # V5 accounts for sets/repetitions; V6 also accounts for the
                # complete default_hold expression. Neither authorizes changing
                # source dose or instruction text. Additional paths fail closed.
                and (set(paths) == volume_paths or set(paths) == volume_paths | {"default_hold"}))
    return True


def withheld_dimensions(row: dict) -> frozenset[str]:
    profile = row.get("clinical_profile")
    markers = profile.get("withheld_numeric_authority") if isinstance(profile, dict) else None
    if not isinstance(markers, dict):
        return frozenset()
    return frozenset(domain for domain, marker in markers.items()
                     if _supported_dimension(domain, marker))


def prescribing_profile(profile: dict) -> dict:
    """Project clinical context, excluding audit-only originals and held dimensions.

    The complete source remains in the registry snapshot. Explicit status and
    affected paths survive for the model; old numbers do not become an alternate
    prescribing source merely because they appear in an audit object.
    """
    domains = withheld_dimensions({"clinical_profile": profile})
    markers = profile.get("withheld_numeric_authority") or {}
    held_progression_locales = ({path.rsplit('.', 1)[1]
                                for path in markers['progression_localization']['source_paths']}
                               if "progression_localization" in domains else set())
    held_progression_paths = (set(markers['progression_fallback']['source_paths'])
                              if "progression_fallback" in domains else set())
    held_paths = {path for domain in domains & {
        "fitt_modality_template", "factory_quantity_lineage", "factory_default_filler"}
        for path in markers[domain]["source_paths"]}
    full_intensity_hold = ("intensity_exertion" in domains and
                          markers["intensity_exertion"].get("scope") == "dimension_only_intensity_authority")

    def project(value, *, fitt=False, path=()):
        if isinstance(value, list):
            return [project(item, fitt=fitt, path=path) for item in value]
        if not isinstance(value, dict):
            return deepcopy(value)
        out = {}
        for key, item in value.items():
            if key in {"remediation_audit", "source_authorization"}:
                continue
            if '.'.join(('clinical_profile', *path, key)) in held_progression_paths | held_paths:
                continue
            if path == ("progression_regression", "localized_progression") and key in held_progression_locales:
                continue
            if key == "withheld_numeric_authority":
                out[key] = ({name: {k: deepcopy(marker[k]) for k in ("status", "scope", "source_paths") if k in marker}
                             if isinstance(marker, dict) else None for name, marker in item.items()}
                            if isinstance(item, dict) else None)
                continue
            if fitt:
                if full_intensity_hold and key == "intensity":
                    continue
                if "context_profile_dosing" in domains and key == "context_profiles":
                    continue
                if "intensity_exertion" in domains and (
                    key in {"rpe", "rpe_cap", "perceived_exertion", "rpe_scale", "intensity_scale", "scale"}
                    or key.startswith("rpe_")
                ):
                    continue
                if "rest" in domains and (key == "rest" or key.startswith("rest_")):
                    continue
                if "fitt_time" in domains and key == "time":
                    continue
                if "rpe_min" in domains and key == "rpe_min":
                    continue
                if domains & {"infant_rpe", "behavioral_non_resistance_dose"} and (
                    key in {"intensity", "rpe", "rpe_cap", "hrr", "heart_rate_target", "perceived_exertion"}
                    or key.startswith(("rpe_", "hrr_"))
                ):
                    continue
                if "behavioral_non_resistance_dose" in domains and (
                    key in {"volume", "tempo", "sets", "reps"} or key.startswith(("sets_", "reps_"))
                ):
                    continue
                if "reps_vs_duration_scope" in domains and (key == "reps" or key.startswith("reps_")):
                    continue
                if "hold_numeric" in domains and (key == "hold" or key.startswith("hold_")):
                    continue
                if domains & {"frequency_localization", "volume_localization", "intensity_exertion", "hold_numeric"} and key == "dosage_descriptions":
                    # These are generated translations of an explicitly unparsed
                    # source. Keep source frequency, not an unverified rendition.
                    continue
            out[key] = project(item, fitt=fitt or key == "fitt_vp", path=(*path, key))
        return out

    return project(profile)


def _withheld_evidence_pmids(row: dict) -> tuple[set[str], bool]:
    """Return ``(exact_withheld_pmid_tokens, is_malformed)`` from bibliographic provenance.

    Strict typed validation: ``withheld_direct_applicability_pmids`` MUST be a ``list``
    of non-empty digit strings (never a bare ``str`` or arbitrary scalar). Malformed
    evidence metadata fails closed for evidence applicability ONLY without crashing or
    disrupting numeric prescribing authority.
    """
    ep = row.get("evidence_provenance")
    if not isinstance(ep, dict):
        return set(), False
    withheld: set[str] = set()
    malformed = False
    raw_list = ep.get("withheld_direct_applicability_pmids")
    if raw_list is not None:
        if not isinstance(raw_list, list):
            malformed = True
        else:
            for item in raw_list:
                if isinstance(item, str) and item.isdigit():
                    withheld.add(item)
                else:
                    malformed = True
    raw_sources = ep.get("sources")
    if raw_sources is not None:
        if not isinstance(raw_sources, list):
            malformed = True
        else:
            for src in raw_sources:
                if isinstance(src, dict) and src.get("direct_applicability") == "withheld_population_mismatch":
                    pm = src.get("pmid")
                    if isinstance(pm, str) and pm.isdigit():
                        withheld.add(pm)
                    else:
                        malformed = True
    return withheld, malformed


def _has_automatic_bibliography_origin(row: dict) -> bool:
    """Return True iff the row carries an explicit automatic-bibliography origin
    witness (durable assignment mode or historical grade disposition key).

    All 11,498 historical PR87 automatic bibliography assignments have zero
    independently authenticated qualification or grading receipts. For any row
    with an explicit automatic-origin witness, the historical recorded grade is
    ALWAYS withheld as a direct prescribing claim — even if the optional grade
    disposition is missing, null, malformed, or self-declared. Unrelated rows
    without an automatic-origin witness retain their independent evidence_level.
    """
    ep = row.get("evidence_provenance")
    if not isinstance(ep, dict):
        return False
    return (
        "automatic_bibliography_assignment_mode" in ep
        or "historical_evidence_grade_disposition" in ep
    )


def prescribing_row(row: dict) -> dict:
    """Nonmutating dose-source projection; never clears a source hold or receipt."""
    domains = withheld_dimensions(row)
    withheld_pmids, malformed_evidence = _withheld_evidence_pmids(row)
    auto_origin = _has_automatic_bibliography_origin(row)
    if not domains and not withheld_pmids and not malformed_evidence and not auto_origin:
        return row
    out = dict(row)
    if malformed_evidence:
        # Fail closed on malformed evidence applicability metadata without crashing or
        # altering numeric prescription dimensions.
        out["evidence_pmids"] = []
        out["evidence_source"] = None
        out["evidence_level"] = None
    else:
        if withheld_pmids:
            if isinstance(row.get("evidence_pmids"), (list, tuple)):
                out["evidence_pmids"] = [
                    p for p in row["evidence_pmids"] if str(p) not in withheld_pmids
                ]
            ev_src = row.get("evidence_source")
            if isinstance(ev_src, str) and any(
                re.search(rf"(?<!\d){re.escape(p)}(?!\d)", ev_src) for p in withheld_pmids
            ):
                out["evidence_source"] = None
        if auto_origin:
            out["evidence_level"] = None
    if not domains:
        return out
    markers = (row.get("clinical_profile") or {}).get("withheld_numeric_authority") or {}
    if "progression_fallback" in domains and "progression_criteria" in (
        markers["progression_fallback"]["source_paths"]
    ):
        out.pop('progression_criteria', None)
    ranges = row.get("dosage_ranges")
    if isinstance(ranges, dict):
        ranges = deepcopy(ranges)
        for key in list(ranges):
            if ("rest" in domains and (key == "rest" or key.startswith("rest_"))
                    or "intensity_exertion" in domains
                    and (key in {"rpe", "intensity_scale", "scale"} or key.startswith("rpe_"))
                    or "rpe_min" in domains and key == "rpe_min"
                    or domains & {"infant_rpe", "behavioral_non_resistance_dose"}
                    and (key in {"intensity", "rpe", "hrr"} or key.startswith(("rpe_", "hrr_")))
                    or "behavioral_non_resistance_dose" in domains
                    and (key in {"sets", "reps", "tempo"} or key.startswith(("sets_", "reps_")))
                    or "reps_vs_duration_scope" in domains and (key == "reps" or key.startswith("reps_"))
                    or "hold_numeric" in domains and (key == "hold" or key.startswith("hold_"))):
                ranges.pop(key)
        out["dosage_ranges"] = ranges
    if "behavioral_non_resistance_dose" in domains:
        out["default_sets"] = out["default_reps"] = None
    if "hold_numeric" in domains:
        out["default_hold"] = None
    if "rpe_min" in domains and isinstance(ranges, dict) and not any(
        ranges.get(key) in {"Borg6-20", "RPE0-10"} for key in ("rpe_scale", "intensity_scale", "scale")
    ):
        # A discarded minimum cannot establish which overlapping exertion scale
        # the surviving number uses. Audit metadata is not a reviewed scale.
        ranges.pop("rpe_max", None)
    if isinstance(row.get("clinical_profile"), dict):
        out["clinical_profile"] = prescribing_profile(row["clinical_profile"])
    # Apply exact declared paths after legacy projection so no copied range or
    # fallback default can restore an archived factory quantity. Subset markers
    # never clear an independent sibling field.
    for domain in domains & {"fitt_modality_template", "factory_quantity_lineage", "factory_default_filler", "hold_numeric"}:
        for path in markers[domain]["source_paths"]:
            keys = path.split('.')
            if keys[0] == "clinical_profile":
                continue  # Already handled by the recursive profile projection.
            parent = out
            for key in keys[:-1]:
                parent = parent.get(key) if isinstance(parent, dict) else None
            if isinstance(parent, dict):
                parent.pop(keys[-1], None)
    return out


_AUTHORED_TEXT_FIELDS = ("intensity", "note", "adaptation", "prerequisite", "review_reason")
_NUM = r"[0-9]+(?:\.[0-9]+)?"
_NUM_RANGE = rf"{_NUM}(?:\s*[-–—]\s*{_NUM}|\s+to\s+{_NUM})?"
_TIME_UNIT = r"(?:seconds?|secs?|s|minutes?|mins?|min)\b"

# Quantities explicitly bound to independent non-exertion metrics/units (HR, BP, SpO2,
# workload, weight, distance, volume, rest/time) so they are never misattributed to RPE.
_INDEPENDENT_METRIC_SPAN = re.compile(
    rf"(?:"
    rf"\b(?:heart\s+rate|hr|pulse|sbp|dbp|bp|blood\s+pressure|spo2|o2\s+sat(?:uration)?)\b"
    rf"\s*(?:below|under|above|over|at|of|<=|>=|<|>|=|:|to|within|between)?\s*"
    rf"{_NUM_RANGE}\s*(?:%|bpm|mmhg|beats\s*/\s*min)?\b"
    rf"|\b{_NUM_RANGE}\s*(?:bpm|mmhg|watts?|w\b|kg|lbs?|pounds?|cmh2o|mets?|l/min|km/h|mph|m/s|%[\s-]*(?:hrmax|hr\s*max|hrr|vo2\s*max|1\s*rm|mvc|peak))\b"
    rf"|\b(?:rest|break|pause\s+between\s+sets|recover(?:y)?)\b[^.;,\n]{{0,24}}\b{_NUM_RANGE}\s*{_TIME_UNIT}"
    rf"|\b{_NUM_RANGE}\s*(?:seconds?|secs?|s|minutes?|mins?|min|hours?|hrs?|h|sets?|reps?|repetitions?|times?|days?|weeks?)\b"
    rf")",
    re.I,
)

# A scale's numeric endpoints identify the instrument, not a patient target.
# Normalize these identifiers before parsing targets in either word order.
_NAMED_EXERTION_SCALE = re.compile(
    r"\b(?:borg\s*cr\s*[-–—]?\s*10|cr\s*[-–—]?\s*10|"
    r"(?:borg|rpe)\s*6\s*[-–—]\s*20|(?:borg|rpe|omni)\s*0\s*[-–—]\s*10)\b",
    re.I,
)
_SCALE_HEAD = r"(?:borg|rpe|omni|perceived\s+exertion|exertion)"
_SCALE_TARGET_CONNECTOR = r"(?:scale|rating|score|level|target|cap|limit|max(?:imum)?|range|of|at|around|about|near|below|under|up\s+to|<=|<|=|:|-|–|—)"
_SCALE_TARGET_AFTER = re.compile(
    rf"\b{_SCALE_HEAD}\b(?:\s*{_SCALE_TARGET_CONNECTOR})*\s*"
    rf"(?<!\d){_NUM_RANGE}(?:\s*/\s*(?:10|20))?(?![\d%])",
    re.I,
)
_RATIO_EXERTION_BEFORE = re.compile(
    rf"(?<!\d){_NUM_RANGE}\s*/\s*(?:10|20)\s*(?:on\s+(?:the\s+)?)?"
    rf"(?:borg|rpe|cr\s*[-–—]?\s*10|omni|perceived\s+exertion|exertion|effort)\b",
    re.I,
)
_ANY_NUMBER = re.compile(rf"(?<!\d){_NUM}(?!\d)")

_HOLD_VERB_TO_TIME = re.compile(
    rf"\b(?:hold(?:ing)?|maintain(?:ing)?\s+(?:the\s+)?(?:hold|contraction|position|stretch|lift))\b"
    rf"(?:\s*[:=]\s*|\s+(?:for|each|it|there|steady|gently|briefly|at\s+the\s+top|at\s+full\s+extension|this\s+position|the\s+position|up\s+to|about|around))*"
    rf"\s*{_NUM_RANGE}\s*{_TIME_UNIT}",
    re.I,
)
_TIME_TO_HOLD_NOUN = re.compile(
    rf"(?<!\d){_NUM_RANGE}\s*[-–—]?\s*(?:seconds?|secs?|s|minutes?|mins?|min)\s*[-–—]?\s*"
    rf"(?:(?:static|isometric|end[- ]range|gentle|brief|sustained|peak)\s+)*hold\b",
    re.I,
)


def _has_authored_numeric_hold_claim(text: str) -> bool:
    """Detect task-and-unit-bound numeric hold duration claims in authored text."""
    if not text:
        return False
    return bool(_HOLD_VERB_TO_TIME.search(text) or _TIME_TO_HOLD_NOUN.search(text))


def _has_authored_numeric_exertion_claim(text: str, *, is_intensity_field: bool = False) -> bool:
    """Detect metric-bound numeric RPE/Borg/CR-10 exertion targets without false-matching
    independent HR, hemodynamic, workload, or rest quantities."""
    if not text:
        return False
    text = _NAMED_EXERTION_SCALE.sub("exertion", text)
    # Bind complete independent quantities before splitting sentences: otherwise
    # the decimal point in 65.5% HRmax or 50.5 W leaves an unbound numeral.
    text = _INDEPENDENT_METRIC_SPAN.sub(" ", text)
    # A labelled target may follow an instrument with a semicolon. Bind only
    # that continuation, so unrelated numerical observations remain separate.
    text = re.sub(rf"\bexertion(?:\s+scale)?\s*;\s*(?=(?:{_SCALE_TARGET_CONNECTOR}\s*)*{_NUM})",
                  "exertion ", text, flags=re.I)
    for clause in re.split(r"[.;\n]+|\b(?:and|but|while)\b", text, flags=re.I):
        cleaned = _INDEPENDENT_METRIC_SPAN.sub(" ", clause).strip()
        if _SCALE_TARGET_AFTER.search(cleaned) or _RATIO_EXERTION_BEFORE.search(cleaned):
            return True
        if is_intensity_field and _ANY_NUMBER.search(cleaned):
            return True
    return False


def authored_dimension_violations(row: dict, exercise: dict) -> list[str]:
    """Reject model-authored reintroduction; do not silently rewrite a prescription."""
    domains = withheld_dimensions(row)
    errors = []
    # Typed authored field validation before semantic checks and rendering:
    # non-string intensity (e.g. bare int 3, list, dict) fails closed instead of crashing render().
    raw_intensity = exercise.get("intensity")
    if raw_intensity is not None and not isinstance(raw_intensity, str):
        errors.append("Authored intensity must be a string or null; bare numeric or non-string intensity is invalid")
    # A corroborated continuous treatment interval is not a repetition or a
    # shortened stage template. Infer from the current source, never an archived
    # context value or a cached/model-provided quantity_scope object.
    from .dose import read_duration
    from .quantity_scope import infer_quantity_scope, accepts_duration, accepts_repetitions
    source = prescribing_row(row)
    if scope := infer_quantity_scope(source, read_duration(source)):
        minutes = exercise.get("duration_minutes")
        try:
            if exercise.get("duration_seconds") is not None:
                exact_minutes = Fraction(str(exercise["duration_seconds"])) / 60
                if minutes is not None and Fraction(str(minutes)) != exact_minutes:
                    errors.append("Continuous treatment duration units disagree")
                minutes = exact_minutes
        except (ValueError, TypeError, ZeroDivisionError):
            minutes = None
        if not accepts_duration(scope, minutes):
            errors.append("Duration is outside the source's continuous overnight treatment interval")
        if (not accepts_repetitions(scope, exercise.get("reps"))
                or exercise.get("sets") is not None or exercise.get("hold_seconds") is not None):
            errors.append("Continuous overnight treatment must use total duration, not sets, repetitions or per-repetition holds")
    if "behavioral_non_resistance_dose" in domains and any(exercise.get(k) is not None for k in ("sets", "reps")):
        errors.append("Resistance sets/repetitions are withheld for this behavioral intervention")
    if "reps_vs_duration_scope" in domains and exercise.get("reps") is not None:
        errors.append("Repetition counts are withheld: the registry source states duration")

    authored_texts = {
        key: exercise.get(key)
        for key in _AUTHORED_TEXT_FIELDS
        if isinstance(exercise.get(key), str) and exercise.get(key).strip()
    }
    if "hold_numeric" in domains:
        if exercise.get("hold_seconds") is not None or any(
            _has_authored_numeric_hold_claim(val) for val in authored_texts.values()
        ):
            errors.append("Numeric hold duration is withheld due to source contradiction; follow recorded action instructions")

    if domains & {"infant_rpe", "behavioral_non_resistance_dose"}:
        all_text = "\n".join(authored_texts.values())
        if re.search(
            r"(?:\b(?:rpe|borg|hrr|omni)\b[^.;\n]*\d|\d[^.;\n]*\b(?:rpe|borg|hrr|omni)\b)",
            all_text, re.I
        ) or any(
            _has_authored_numeric_exertion_claim(val, is_intensity_field=(k == "intensity"))
            for k, val in authored_texts.items()
        ):
            errors.append("Numeric adult exertion is withheld for this intervention")
    markers = (row.get("clinical_profile") or {}).get("withheld_numeric_authority") or {}
    if (
        "intensity_exertion" in domains
        and isinstance(markers.get("intensity_exertion"), dict)
        and markers["intensity_exertion"].get("status") == "withheld_unverified_generated_numeric_rpe"
    ):
        if (raw_intensity is not None and not isinstance(raw_intensity, str)) or any(
            _has_authored_numeric_exertion_claim(val, is_intensity_field=(k == "intensity"))
            for k, val in authored_texts.items()
        ):
            errors.append("Unverified numeric RPE/Borg target is withheld for this intervention")
    return errors


def prescription_hold(row: dict) -> str | None:
    """Return the explicit source hold; absence is not a claim of clinical approval."""
    profile = row.get("clinical_profile")
    if not isinstance(profile, dict) or "withheld_numeric_authority" not in profile:
        return None
    markers = profile["withheld_numeric_authority"]
    if not isinstance(markers, dict):
        return "Invalid registry withholding decision"
    for domain, marker in markers.items():
        if not isinstance(marker, dict) or not isinstance(marker.get("status"), str):
            return f"Invalid registry withholding decision: {domain}"
        status = marker["status"]
        if not _supported_dimension(domain, marker):
            return f"Registry instruction requires source review: {domain} ({status})"
    return None
