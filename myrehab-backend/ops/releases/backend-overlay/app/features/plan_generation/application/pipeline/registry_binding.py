"""Registry binding after authoring: media states, binding problems, exercise
drafts and registry-support statements.

Moved from candidate_pipeline.py unchanged; candidate_pipeline re-exports the names
other modules import from it.
"""

from __future__ import annotations

import json
import re
from fractions import Fraction

from typing import Any, Iterable, Mapping, Sequence

from app.features.plan_generation.application.registry_naming import registry_display_name
from app.features.plan_generation.application.ports import RegistryExercise
from app.core.exercise_locale import stored_instruction
from app.features.plan_generation.application.registry_assets import missing_registry_assets  # noqa: F401 - public helper
from app.features.plan_generation.application.pipeline.assessment import ABSTAINING_PLAN_VERDICTS
from app.features.plan_generation.application.pipeline.claim_paths import (
    _CITATION_SCOPE_VERDICTS,
    _provenance_only,
)
from app.features.plan_generation.application.pipeline.registry_dose_support import (
    dose_comparison,
    dose_support_state,
    is_unreviewed_placeholder,
)
from app.features.plan_generation.domain.registry_recording import (
    NOT_RECORDED,
    RECORDED_SOURCE_UNREVIEWED,
    safety_metadata_recording,
)
from app.features.plan_generation.domain.media_lifecycle import LIBRARY_BOUND


# REGISTRY SAFETY METADATA THAT WAS NEVER RECORDED IS TOLD TO THE DOCTOR (audit
# 2026-10-06, P6). A delivered registry exercise whose row did not record its
# contraindications or precautions is named, per exercise and field, so the
# doctor never reads an empty field as "none". One finding per exercise; its
# kind names which fields, so the persisted row (PlanFinding keeps only its
# code) still says exactly what is unknown. review_localization carries each
# kind in en/ru/uz/uz-cyrl.
SAFETY_METADATA_NOT_RECORDED_FINDINGS: dict[tuple[str, ...], str] = {
    ("contraindications", "precautions"): "registry_safety_metadata_not_recorded",
    ("contraindications",): "registry_contraindications_not_recorded",
    ("precautions",): "registry_precautions_not_recorded",
}
SAFETY_METADATA_UNREVIEWED_FINDING = "registry_safety_metadata_unreviewed"


def unrecorded_safety_metadata(
    plan: Mapping[str, Any], registry: Mapping[str, RegistryExercise]
) -> list[dict[str, Any]]:
    """[{finding_kind, path, registry_id, fields}] for each delivered registry exercise whose
    row did not record a safety field or holds an unreviewed source-enrichment safety subset.
    Structure only: no field content is read."""
    out: list[dict[str, Any]] = []
    for phase_index, phase in enumerate(plan.get("phases") or [] if isinstance(plan, Mapping) else []):
        if not isinstance(phase, Mapping):
            continue
        for exercise_index, exercise in enumerate(phase.get("exercises") or []):
            if not isinstance(exercise, Mapping):
                continue
            row = registry.get(str(exercise.get("exercise_id") or exercise.get("registry_id") or ""))
            if row is None:
                continue
            states = safety_metadata_recording(row)
            path = f"phases.{phase_index}.exercises.{exercise_index}"
            fields = tuple(f for f, s in states.items() if s == NOT_RECORDED)
            if fields:
                out.append({
                    "finding_kind": SAFETY_METADATA_NOT_RECORDED_FINDINGS[fields],
                    "path": path,
                    "registry_id": str(row.exercise_id),
                    "fields": list(fields),
                })
            unreviewed = tuple(f for f, s in states.items() if s == RECORDED_SOURCE_UNREVIEWED)
            if unreviewed:
                out.append({
                    "finding_kind": SAFETY_METADATA_UNREVIEWED_FINDING,
                    "path": path,
                    "registry_id": str(row.exercise_id),
                    "fields": list(unreviewed),
                })
    return out


def case_safety_risk_fact_ids(assessment: Mapping[str, Any] | None) -> list[str]:
    """The fact ids Call 1 recorded as safety risks of this case (REG-3).

    Two Call 1 answers, never a word list: the `contraindications` safety domain
    marked relevant (its origin ids), and facts Call 1 classified `alert`
    (precautions, restrictions, contraindications, risks). [] when Call 1 gave
    neither, or no assessment is supplied.
    """
    if not isinstance(assessment, Mapping):
        return []
    ids: list[str] = []
    for row in assessment.get("safety_domain_relevance") or ():
        if isinstance(row, Mapping) and row.get("safety_domain") == "contraindications" and row.get("relevant") is True:
            ids.extend(str(i) for i in row.get("origin_ids") or () if str(i).strip())
    for fact in assessment.get("facts") or ():
        if isinstance(fact, Mapping) and fact.get("category") == "alert":
            identifier = str(fact.get("fact_id") or fact.get("id") or fact.get("source_id") or "").strip()
            if identifier:
                ids.append(identifier)
    return sorted(set(ids))


def unrecorded_safety_findings(
    plan: Mapping[str, Any], registry: Mapping[str, RegistryExercise],
    *, assessment: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """The pipeline finding for each gap `unrecorded_safety_metadata` names.

    The ONE shape of this finding: the pipeline appends exactly these dicts to
    its findings, and the published contract scenarios build theirs here too.

    REG-3 (staging TKA 8b29f360, RHEUV3_022): unknown safety metadata in a case
    whose Call 1 recorded safety risks asks for the doctor's attention and names
    those risk facts (`case_risk_fact_ids`); without them it stays a disclosure.
    """
    from app.features.plan_generation.domain.finding_subjects import subjects_for

    risks = case_safety_risk_fact_ids(assessment)
    return [
        {
            "kind": gap["finding_kind"],
            "outcome": "DOCTOR_ATTENTION" if risks else "PROCEED",
            **({"case_risk_fact_ids": list(risks)} if risks else {}),
            "detail": (
                f"registry row {gap['registry_id']} lists unreviewed source-enriched "
                f"{' and '.join(gap['fields'])}: not clinically reviewed or complete"
                if gap["finding_kind"] == SAFETY_METADATA_UNREVIEWED_FINDING
                else f"registry row {gap['registry_id']} has not recorded "
                f"{' or '.join(gap['fields'])}: unknown, not none"
            ),
            "paths": [gap["path"]],
            "registry_id": gap["registry_id"],
            "fields": list(gap["fields"]),
            "subjects": subjects_for([gap["path"]], plan=plan),
        }
        for gap in unrecorded_safety_metadata(plan, registry)
    ]


# THE THREE MEDIA STATES, AND WHY THE SERVER OWNS THEM.
#
# An exercise and its demonstration video are different things, and conflating
# them has cost this system twice: once when a boolean "has video" collapsed
# "this movement needs no demonstration" and "this movement wants one and we do
# not have it" into the same answer, and once when video status became the
# primary sort of the candidate pool, so the patient got the exercises that had
# footage rather than the exercises they needed.
#
# So media is bound HERE, after authoring, from the registry row — never chosen
# by the model, which is not even told which exercises have video. There are
# exactly three legitimate outcomes:
#
#   BOUND         the registry holds a verified video: the exact canonical URL.
#   NOT_REQUIRED  the registry says this movement needs no demonstration:
#                 video is null, and that null is a real answer.
#   DOCTOR_MAY_ADD a demonstration would help and we do not have one — including
#                 every exercise the model authored that the catalog does not
#                 hold. The exercise is KEPT. The doctor may add a URL through
#                 the existing ingest, preview and confirm workflow before
#                 approving.
MEDIA_STATES: tuple[str, ...] = ("BOUND", "NOT_REQUIRED", "DOCTOR_MAY_ADD")


def name_registry_exercises(
    plan: Any, registry: Mapping[str, RegistryExercise], target_language: str
) -> None:
    """Give each offered registry exercise the author left unnamed its registry name.

    The author is not asked to write a registry exercise's name (ledger HX
    D-08): `bind_media` replaces it with the registry's own reviewed display
    name in the plan language anyway, so a written name was re-translated owned
    content thrown away on every plan. Done right after authoring, before the
    plan body is graded, so an empty name on a registry exercise is never a
    structural fault. Only an EMPTY name is filled: an authored name stays for
    `bind_media` to rebind and record. An id the registry did not offer, or a row
    without a name in this language, is left for the checks that name it.
    """
    if not isinstance(plan, dict):
        return
    for phase in plan.get("phases") or []:
        for exercise in (phase.get("exercises") or []) if isinstance(phase, dict) else []:
            if not isinstance(exercise, dict) or str(exercise.get("name") or "").strip():
                continue
            row = registry.get(str(exercise.get("exercise_id") or exercise.get("registry_id") or ""))
            canonical = registry_display_name(row, target_language) if row is not None else None
            if canonical:
                exercise["name"] = canonical


# How each maps onto the vocabulary the delivered plan already uses. The
# delivered set cannot tell "we have none and a doctor may add one" from "we
# have none", so the ledger keeps the distinction and the plan carries the word
# the screen knows.
_DELIVERED_MEDIA_STATE: dict[str, str] = {
    "BOUND": "available",
    "NOT_REQUIRED": "not_required",
    "DOCTOR_MAY_ADD": "unavailable",
}

# A REGISTRY VIDEO AWAITING THE DOCTOR'S CONFIRMATION (RG-6, OM-73, D-20).
# A DOCTOR_MAY_ADD binding with a `preview_candidate_url` is not "no video": the
# registry holds one that no content review has cleared. Delivered as
# "unavailable" it read exactly like an absent video (22 of 28 bound exercises
# in the 2026-10-04 live runs). The doctor previews and confirms it for this
# patient's plan (media_routes preview/confirm); until then `video_url` stays
# empty and the patient receives no video. 4-language text:
# review_localization REGISTRY_VIDEO_AWAITING_CONFIRMATION.
AWAITING_CONFIRMATION = "awaiting_confirmation"
DELIVERED_MEDIA_STATES = frozenset(_DELIVERED_MEDIA_STATE.values()) | {AWAITING_CONFIRMATION}


# A CATALOGUE URL IS NOT PLAN MEDIA (P3 native gateway root, 2026-10-08).
#
# A clinically reviewed registry row was bound BOUND with its raw static address
# (`row.video_url`): the clinical review is an exercise/video association, not
# permission to store or deliver those bytes, and a public alias is not a managed
# asset. The final server-owned stage now asks the native adoption boundary
# (infrastructure/native_plan_media.py) to admit each reviewed demonstration
# under the actual worker claim and current source rights. Only its outcome can
# give an exercise a demonstration, and only as a managed preview the Doctor
# confirms explicitly for this exact revision (confirmed_at is never filled
# here). Everything else is an explicit per-exercise reason; the exercise
# itself is always kept, and optional media never stops the plan.
NATIVE_MEDIA_REASON_CODES: frozenset[str] = frozenset(
    {
        # no server admission ran, or it could not state a more exact reason
        "NATIVE_MEDIA_ADMISSION_UNAVAILABLE",
        # current source rights for this exact resource, use and recipient are absent
        "NATIVE_MEDIA_SOURCE_AUTHORITY_UNAVAILABLE",
        # no admitted private object (or private storage) holds the reviewed bytes
        "NATIVE_MEDIA_STORAGE_UNAVAILABLE",
        # the recorded clinical review changed or no longer matches
        "NATIVE_MEDIA_REVIEW_CHANGED",
    }
)
NATIVE_MEDIA_CONFIRMATION_REQUIRED = "REGISTRY_MEDIA_CONFIRMATION_REQUIRED"
# OWNER MEDIA RULE 1: an admitted approved library video binds at generation and
# the doctor's PLAN approval releases it (media_binding.confirmed_media reads
# `release`); no per-exercise confirmation is asked.
LIBRARY_VIDEO_BOUND = "LIBRARY_VIDEO_BOUND"
RELEASED_BY_PLAN_APPROVAL = "plan_approval"
LIBRARY_BOUND_REASON = (
    "the approved internal library video is bound; the doctor's plan approval releases it to the patient"
)
ADAPTED_PROCEDURE_VIDEO_REASON = (
    "the reviewed video shows the library procedure and this exercise's instructions are adapted for the patient; "
    "the doctor confirms it for this exercise"
)
_NATIVE_MEDIA_REASONS: dict[str, str] = {
    "NATIVE_MEDIA_ADMISSION_UNAVAILABLE": "the reviewed demonstration was not admitted for this plan",
    "NATIVE_MEDIA_SOURCE_AUTHORITY_UNAVAILABLE": "current source permission for this demonstration is unavailable",
    "NATIVE_MEDIA_STORAGE_UNAVAILABLE": "no private stored copy of the reviewed demonstration is available",
    "NATIVE_MEDIA_REVIEW_CHANGED": "the demonstration's clinical review changed; it is not attached",
}


def registry_review_digest(review: Mapping[str, Any]) -> str:
    """Stable identity of a recorded clinical review, safe to place in a plan."""
    import hashlib

    material = json.dumps(dict(review), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def native_media_requests(
    plan: Mapping[str, Any], registry: Mapping[str, RegistryExercise]
) -> list[tuple[str, dict[str, Any], RegistryExercise]]:
    """(path, bound exercise, row) for every exercise whose row holds a reviewed video.

    Exactly the exercises the final stage must ask the server to admit: the
    registry's own reviewed association, never a nearest or substitute video.
    """
    from app.core.registry_media_authority import recorded_review

    out: list[tuple[str, dict[str, Any], RegistryExercise]] = []
    for phase_index, phase in enumerate(plan.get("phases") or [] if isinstance(plan, Mapping) else []):
        if not isinstance(phase, Mapping):
            continue
        for exercise_index, exercise in enumerate(phase.get("exercises") or []):
            if not isinstance(exercise, dict):
                continue
            row = registry.get(str(exercise.get("exercise_id") or exercise.get("registry_id") or ""))
            if (
                row is not None
                and str(row.video_status or "") != "not_required"
                and row.has_verified_video
                and row.video_url
                and recorded_review(getattr(row, "video_content_review", None))
            ):
                out.append((f"phases.{phase_index}.exercises.{exercise_index}", exercise, row))
    return out


def _admitted_media(
    outcome: Any, row: RegistryExercise, exercise: Mapping[str, Any]
) -> tuple[dict[str, Any] | None, str]:
    """A server admission outcome for exactly this row and bound exercise, or the reason it is refused."""
    from app.features.plan_generation.application.media_binding import exercise_fingerprint, managed_media_path

    if not isinstance(outcome, Mapping):
        return None, "NATIVE_MEDIA_ADMISSION_UNAVAILABLE"
    if "asset_id" not in outcome:
        reason = str(outcome.get("reason_code") or "")
        return None, reason if reason in NATIVE_MEDIA_REASON_CODES else "NATIVE_MEDIA_ADMISSION_UNAVAILABLE"
    url = str(outcome.get("url") or "")
    asset_id = str(outcome.get("asset_id") or "")
    path = managed_media_path(url)
    if (
        outcome.get("registry_id") != row.exercise_id
        or not asset_id
        or not outcome.get("managed_object_id")
        or path is None
        or not path.endswith(f"/media/{asset_id}/content")
        or url != path
    ):
        return None, "NATIVE_MEDIA_ADMISSION_UNAVAILABLE"
    if outcome.get("registry_content_review") != getattr(row, "video_content_review", None):
        return None, "NATIVE_MEDIA_REVIEW_CHANGED"
    # Admitted for this exact clinical exercise content, not merely this row.
    if outcome.get("exercise_fingerprint") != exercise_fingerprint(dict(exercise)):
        return None, "NATIVE_MEDIA_ADMISSION_UNAVAILABLE"
    return dict(outcome), ""


# A-CLIN-2 fix round 1, ruling 4: this message reaches the doctor, not just an
# operator, so it is honest in the plan's own language rather than the
# operator English every other `technical_failure` dict in this module
# carries. Keyed by the delivered language code itself (ledger C2-3: folding
# uz-cyrl to its family served an Uzbek-Cyrillic doctor Latin text); an
# unmapped language gets the English text rather than nothing.
_REGISTRY_POOL_EMPTY_MESSAGES: dict[str, str] = {
    "en": (
        "No exercise in the library matches this case yet, so a plan cannot "
        "be generated until exercises are added."
    ),
    "ru": (
        "В библиотеке пока нет упражнений, подходящих для этого случая, "
        "поэтому план не может быть сформирован, пока упражнения не будут "
        "добавлены."
    ),
    "uz": (
        "Ushbu holatga mos keladigan mashq kutubxonada hozircha topilmadi, "
        "shuning uchun mashqlar qo'shilmaguncha reja tuzib bo'lmaydi."
    ),
    "uz-cyrl": (
        "Ушбу ҳолатга мос келадиган машқ кутубхонада ҳозирча топилмади, "
        "шунинг учун машқлар қўшилмагунча режа тузиб бўлмайди."
    ),
}


class RegistryTranslationUnavailable(ValueError):
    """A selected canonical exercise lacks a valid stored target translation."""


_EXERCISE_ANCESTOR = re.compile(r"^(?:phases|phases\.\d+|phases\.\d+\.exercises(?:\.\d+(?:\..*)?)?)$")


def touches_exercises(path: str) -> bool:
    """Whether a plan path is an exercise, inside one, or an ancestor holding exercises.

    A repair that patched such a path may have changed an exercise's identity or
    name, so its names are bound again; any other path leaves every exercise as
    bound (HX F-G14).
    """
    return bool(_EXERCISE_ANCESTOR.match(str(path or "")))


#: `instructions_basis` values the Author declares (entities.Exercise).
REGISTRY_AS_WRITTEN = "registry_as_written"
PATIENT_ADAPTED = "patient_adapted"


def registry_instruction(
    exercise: Mapping[str, Any], row: RegistryExercise, target_language: str
) -> tuple[str | None, str, str, dict[str, str] | None]:
    """(instruction, provenance state, applicability, rebind record) for a registry exercise.

    THE ONE RULE for a registry exercise's instruction (REG-2). The stored
    generic text is the instruction only when the Author did not declare it
    inapplicable; a declared `patient_adapted` instruction is kept as written,
    and when that adaptation is absent (a verifier-withheld draft) the field
    stays empty for the doctor rather than falling back to the text the Author
    judged untrue for this Patient. A row without stored text keeps the
    author's text. `rebind record` is set only when non-empty authored text is
    replaced (a paraphrase of the reviewed text).
    """
    stored = stored_instruction(getattr(row, "instructions", None), target_language)
    authored = str(exercise.get("instructions") or "").strip()
    basis = exercise.get("instructions_basis")
    if not stored:
        return (exercise.get("instructions"), PATIENT_ADAPTED if authored else "none",
                "no_registry_text", None)
    if basis == PATIENT_ADAPTED:
        return (authored or None, PATIENT_ADAPTED if authored else "none",
                "declared_not_applicable", None)
    applicability = "declared_as_written" if basis == REGISTRY_AS_WRITTEN else "not_declared"
    if adaptation_refusal(exercise):
        # The reviewed text is shown because a rewrite was refused, not because the author declared it true
        # for this Patient: the record says so (ADAPT-C).
        applicability = ADAPTATION_REFUSED
    change = None
    if authored and authored != stored:
        change = {"exercise_id": row.exercise_id, "field": "instructions", "was": authored, "now": stored}
    return stored, "registry_text", applicability, change


#: Why a declared patient adaptation was not admitted (the reviewed procedure is used).
ADAPTATION_WITHOUT_NAMED_CONFLICT = "adaptation_without_named_conflict"
ADAPTATION_DROPPED_REVIEWED_SENTENCES = "adaptation_dropped_reviewed_sentences"
ADAPTATION_OUTSIDE_QUOTED_CONFLICTS = "adaptation_outside_quoted_conflicts"
#: `instructions_applicability` of a reviewed text shown because a rewrite was refused.
ADAPTATION_REFUSED = "adaptation_refused"
#: The finding that tells the doctor the reviewed procedure replaced unadmitted rewrites.
REGISTRY_ADAPTATION_NOT_ADMITTED = "registry_adaptation_not_admitted"
#: A refused rewrite that named a real sentence and real facts: the question stays open for the doctor.
REGISTRY_INSTRUCTION_CONFLICT_UNRESOLVED = "registry_instruction_conflict_unresolved"
#: An admitted adaptation: the sentences of the reviewed procedure this Patient's text replaces.
REGISTRY_PROCEDURE_ADAPTED = "registry_procedure_adapted"
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def _sentence_list(text: str) -> list[str]:
    """The sentences of `text` in order, each compared by its words."""
    return [" ".join(part.split()).rstrip(".!? ") for part in _SENTENCE_END.split(text or "") if part.strip()]


def _sentences(text: str) -> set[str]:
    return set(_sentence_list(text))


def _changes_only_at_quoted(procedure: Sequence[str], quoted: set[str], rewrite: Sequence[str]) -> bool:
    """Whether `rewrite` holds every unquoted sentence of `procedure` in its order, with anything new only in a place
    a quoted sentence held. Structure only: what the new words say is VERIFY's to judge."""
    at, slot_open = 0, False
    for sentence in procedure:
        if sentence in quoted:
            slot_open = True
            continue
        if sentence not in rewrite[at:]:
            return False
        found = rewrite.index(sentence, at)
        if found > at and not slot_open:
            return False
        at, slot_open = found + 1, False
    return slot_open or at == len(rewrite)


def adaptation_refusal(exercise: Mapping[str, Any]) -> dict[str, Any] | None:
    """The server's record that this exercise's rewrite was refused at admission, or None."""
    provenance = exercise.get("registry_provenance")
    refusal = provenance.get("adaptation_refusal") if isinstance(provenance, Mapping) else None
    return dict(refusal) if isinstance(refusal, Mapping) else None


def admit_instruction_adaptations(
    plan: Mapping[str, Any], registry: Mapping[str, RegistryExercise], patient_fact_ids: Iterable[str],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """(plan, records): each declared `patient_adapted` registry instruction is kept only
    when every conflict it names quotes a sentence of the row's stored English procedure
    and cites accepted facts of this Patient (fact ids, never source ids), and the rewrite
    keeps every other sentence of that procedure, in order, adding nothing away from a
    quoted place: an admitted adaptation differs from the reviewed text only at the quoted
    conflicts. Whether a cited fact is the one that makes the sentence untrue is VERIFY's.
    Otherwise it becomes `registry_as_written`,
    the reviewed procedure is bound in every language, and the refusal travels on the
    exercise (`registry_provenance.adaptation_refusal`), so neither the verifier nor the
    doctor reads a refused objection as a declaration that the text is true for this Patient.

    Runs once, on the AUTHOR's answer, before binding and Verify. A stored or edited plan
    is never re-judged here (bind_media keeps a declared adaptation as it is)."""
    facts = {str(fact) for fact in patient_fact_ids}
    plan = json.loads(json.dumps(plan))
    records: list[dict[str, Any]] = []
    for pi, phase in enumerate(plan.get("phases") or []):
        for ei, exercise in enumerate((phase or {}).get("exercises") or [] if isinstance(phase, dict) else []):
            if not isinstance(exercise, dict) or exercise.get("instructions_basis") != PATIENT_ADAPTED:
                continue
            row = registry.get(str(exercise.get("exercise_id") or ""))
            stored = stored_instruction(getattr(row, "instructions", None), "en") if row is not None else None
            if not stored:
                continue
            procedure = _sentences(stored)
            conflicts = [c for c in exercise.get("instruction_conflicts") or [] if isinstance(c, Mapping)]
            named = [
                {"quote": " ".join(str(c.get("quote") or "").split()), "fact_ids": [str(f) for f in c.get("fact_ids") or []]}
                for c in conflicts
                if " ".join(str(c.get("quote") or "").split()).rstrip(".!? ") in procedure
                and c.get("fact_ids") and all(str(f) in facts for f in c.get("fact_ids") or [])
            ]
            dropped: list[str] = []
            reason = ADAPTATION_WITHOUT_NAMED_CONFLICT
            if conflicts and len(named) == len(conflicts):
                quoted = {row_conflict["quote"].rstrip(".!? ") for row_conflict in named}
                rewrite = _sentence_list(str(exercise.get("instructions") or ""))
                dropped = [s for s in _sentence_list(stored) if s not in quoted and s not in rewrite]
                if rewrite and _changes_only_at_quoted(_sentence_list(stored), quoted, rewrite):
                    exercise["instruction_conflicts"] = named
                    continue
                reason = (ADAPTATION_DROPPED_REVIEWED_SENTENCES if dropped or not rewrite
                          else ADAPTATION_OUTSIDE_QUOTED_CONFLICTS)
            records.append({
                "exercise_id": row.exercise_id, "field": "instructions",
                "path": f"phases.{pi}.exercises.{ei}", "was": exercise.get("instructions"),
                "reason": reason, "conflicts_named": len(conflicts), "conflicts_admitted": len(named),
                "dropped_sentences": dropped, "conflicts": named,
            })
            exercise["instructions_basis"] = REGISTRY_AS_WRITTEN
            exercise["instructions"] = None
            exercise["instruction_conflicts"] = []
            exercise["registry_provenance"] = {"adaptation_refusal": {
                "reason": reason, "conflicts": named, "dropped_sentences": dropped}}
    return plan, records


def _adapted_exercises(plan: Mapping[str, Any]) -> list[tuple[str, Mapping[str, Any]]]:
    """(path, exercise) of every exercise holding an admitted adaptation with its named conflicts."""
    out: list[tuple[str, Mapping[str, Any]]] = []
    for pi, phase in enumerate(plan.get("phases") or []):
        for ei, exercise in enumerate((phase or {}).get("exercises") or [] if isinstance(phase, Mapping) else []):
            if (isinstance(exercise, Mapping) and exercise.get("instructions_basis") == PATIENT_ADAPTED
                    and exercise.get("instruction_conflicts")):
                out.append((f"phases.{pi}.exercises.{ei}", exercise))
    return out


def admit_adaptations_for_outcome(outcome: Any, plan: Mapping[str, Any], candidates: Iterable[RegistryExercise],
                                  patient_fact_ids: Iterable[str]) -> dict[str, Any]:
    """The AUTHOR's plan with unadmitted rewrites replaced by the reviewed procedure.

    A declared adaptation is admitted only with conflicts quoted from the stored
    procedure and cited to this Patient's accepted facts; otherwise the reviewed
    procedure is bound in every language, the dropped rewrite is recorded in the
    encrypted audit (registry_names_rebound), and ONE record tells the doctor, never
    one row per exercise. An exercise the doctor has to look at gets its own row: an
    admitted adaptation (the patient's text departs from the reviewed one) and a refusal
    that named a true sentence and real facts (the objection is still open)."""
    from app.features.plan_generation.domain.finding_subjects import subjects_for

    admitted, not_admitted = admit_instruction_adaptations(
        plan, {row.exercise_id: row for row in candidates}, patient_fact_ids)
    outcome.registry_names_rebound.extend(not_admitted)
    open_rows = {row["path"]: row["conflicts"] for row in not_admitted if row.get("conflicts")}
    if open_rows:
        paths = sorted(open_rows)
        outcome.findings.append({
            "kind": REGISTRY_INSTRUCTION_CONFLICT_UNRESOLVED,
            "outcome": "DOCTOR_ATTENTION",
            "detail": (f"{len(paths)} exercise(s) show the reviewed procedure although the author named a sentence "
                       "of it that this patient's facts make untrue and the rewrite was not admitted"),
            "paths": paths,
            "subjects": subjects_for(paths, plan=admitted),
            "quoted_by_path": {path: [row["quote"] for row in open_rows[path]] for path in paths},
        })
    adapted = {
        path: [str(row.get("quote") or "") for row in exercise.get("instruction_conflicts") or []]
        for path, exercise in _adapted_exercises(admitted)
    }
    if adapted:
        paths = sorted(adapted)
        outcome.findings.append({
            "kind": REGISTRY_PROCEDURE_ADAPTED,
            "outcome": "DOCTOR_ATTENTION",
            "detail": f"{len(paths)} exercise(s) change the reviewed procedure for this patient at named sentences",
            "paths": paths,
            "subjects": subjects_for(paths, plan=admitted),
            "quoted_by_path": {path: adapted[path] for path in paths},
        })
    for reason, cause in (
        (ADAPTATION_WITHOUT_NAMED_CONFLICT, "named no sentence of it that this patient's facts make untrue"),
        (ADAPTATION_DROPPED_REVIEWED_SENTENCES, "left out reviewed sentences it did not name as untrue"),
        (ADAPTATION_OUTSIDE_QUOTED_CONFLICTS, "changed the procedure away from the sentences it named as untrue"),
    ):
        count = sum(1 for row in not_admitted if row["reason"] == reason)
        if count:
            outcome.findings.append({
                "kind": REGISTRY_ADAPTATION_NOT_ADMITTED,
                "outcome": "DOCTOR_ATTENTION",
                "reason": reason,
                "detail": f"{count} registry exercise(s) use the reviewed library procedure: the author's rewrite {cause}",
            })
    return admitted


def draft_registry_instruction(
    exercise: Mapping[str, Any], row: RegistryExercise | None, target_language: str
) -> str | None:
    """The registry text a verifier-withheld draft keeps, or None.

    The server's stored text stays on a draft (it is not the author's prose),
    except where the Author declared it not true for this Patient (REG-2)."""
    if row is None or exercise.get("instructions_basis") == PATIENT_ADAPTED:
        return None
    return stored_instruction(getattr(row, "instructions", None), target_language)


def bind_media(
    plan: dict[str, Any],
    registry: dict[str, RegistryExercise],
    target_language: str = "",
    *,
    include_media: bool = True,
    managed_media: Mapping[str, Any] | None = None,
    defer_amount_conflicts: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, str]]]:
    """Attach the registry's own name, evidence and media state to every exercise.

    Returns the plan, the media ledger and the list of names rebound to the
    registry, so a reviewer can see every server-owned decision and its reason
    without re-deriving it.

    `managed_media` is the final server stage's admission outcome per exercise
    path (see NATIVE_MEDIA_REASON_CODES). A reviewed registry video is offered
    only as that managed preview; a raw catalogue URL never binds.

    `defer_amount_conflicts`: an amount a reviewed not_required row excludes is
    bound with its requirement and left for verification to refuse (the
    generation pipeline before and during VERIFY); otherwise it is refused here
    (AmountRequirementConflict).
    """
    from app.core.registry_media_authority import recorded_review
    rebound: list[dict[str, str]] = []
    # A DEEP COPY, BECAUSE BINDING WRITES INTO THE EXERCISES.
    #
    # The plan arrives from the provider and belonged to the caller. A shallow
    # copy shares the phases, so binding wrote `video` and `media_state` into
    # the caller`s own object — harmless in production, where every response is
    # fresh, and immediately visible under test, where a scripted response is
    # reused: the second run received a plan already carrying media and was
    # correctly refused for carrying media the author must not choose. Anything
    # that replays a recorded response hits the same thing.
    plan = json.loads(json.dumps(plan))
    bindings: list[dict[str, Any]] = []
    for phase_index, phase in enumerate(plan.get("phases") or []):
        if not isinstance(phase, dict):
            continue
        for exercise_index, exercise in enumerate(phase.get("exercises") or []):
            if not isinstance(exercise, dict):
                continue
            path = f"phases.{phase_index}.exercises.{exercise_index}"
            # The delivered shape names it `exercise_id`; the earlier private
            # shape called it `registry_id`. Both are read so a plan authored
            # either way binds correctly.
            registry_id = str(exercise.get("exercise_id") or exercise.get("registry_id") or "")
            row = registry.get(registry_id) if registry_id else None
            if registry_id and row is None:
                # A NAMED REGISTRY ID THAT IS NOT IN THE OFFERED SNAPSHOT IS AN
                # IDENTITY FAULT, NOT AN AUTHORED EXERCISE (RG-3). This used to
                # fall through and relabel the exercise `ai_suggested` with its
                # id erased, so a stale or invented id silently became "AI
                # content". The author-stage membership check normally stops
                # it first; this is the same boundary at every bind.
                raise RegistryTranslationUnavailable(
                    f"Exercise {path} names registry id {registry_id!r}, which is not an offered registry row."
                )
            # These are server-owned provenance fields, derived from the
            # actual offered registry row rather than an authored default.
            if include_media:
                # Catalogue statements are not verifier verdicts, and a row's
                # catalogue label is not evidence for this Patient (REG-2:
                # staging 092c21f0 served the palliative row's "Module 7:
                # Malignant neoplasm" on a hip-fracture exercise). The label is
                # the row's provenance (`registry_provenance`, below); an
                # authored value never borrows authority either.
                exercise["evidence_source"] = ""
                exercise["evidence_level"] = ""
            if row is None:
                exercise.pop("registry_provenance", None)
            if row is not None:
                # THE REGISTRY'S OWN NAME AND ITS OWN EVIDENCE, NOT THE MODEL'S.
                # `exercise_library.display_name` is curated and reviewed in
                # four languages; a model translating it again per run is the
                # static translation the mandate forbids, and it produced a
                # different Uzbek name from the registry's on 6 of 6 exercises
                # (production job 43a8992) and a different Russian name on 6 of
                # 6 (staging 1f0ab329). The grade and source travelled as null
                # on every delivered exercise for the same reason: nothing
                # copied them off the row.
                canonical = registry_display_name(row, target_language)
                if canonical is None:
                    raise RegistryTranslationUnavailable(
                        f"Canonical translation unavailable: {row.exercise_id} ({target_language or 'en'}); registry review is required."
                    )
                # A REBIND IS A REPLACEMENT OF TEXT, NEVER THE FILLING OF AN
                # EMPTY FIELD. The final bind's caller stops the job when the
                # ledger says canonical text changed after verification, which
                # is right for a rewrite. An empty field filled with the
                # registry's own stored text is not a rewrite: a draft
                # exercise (draft_exercise) withholds the author's fields and
                # the final bind then restored the registry instruction — and
                # recorded it as a change, so every job with a draft failed
                # REGISTRY_BINDING_MISSING (staging jobs 1381f597, aa9592cf,
                # 2026-09-29). Only a non-empty `was` is a rebind.
                if canonical and str(exercise.get("name") or "").strip() != canonical:
                    was = str(exercise.get("name") or "").strip()
                    if was:
                        rebound.append(
                            {"exercise_id": row.exercise_id, "was": was, "now": canonical}
                        )
                    exercise["name"] = canonical
                # THE REGISTRY'S GENERIC TEXT IS REUSED, NEVER REGENERATED, AND
                # NEVER PASSED OFF AS THIS PATIENT'S INSTRUCTION (REG-2).
                # Every canonical exercise carries reviewed four-language
                # "how to perform" text (catalogue v1143), written for the row,
                # not for a patient. Bound unconditionally it told a POD-7 hip
                # patient "Start day 1 post-op" and a TKA patient a heart-failure
                # caution (staging 092c21f0, 8b29f360). The Author decides, before
                # Verify, whether it is true for this Patient as written
                # (`instructions_basis`); the server then binds the stored text
                # verbatim (an undeclared paraphrase is still replaced: the
                # reviewed text is not re-translated) or keeps the declared
                # patient adaptation, which is never overwritten and over which
                # the generic text is never restored. Either way the text's
                # origin is labelled in `registry_provenance`.
                instruction, state, applicability, change = registry_instruction(
                    exercise, row, target_language
                )
                if change is not None:
                    rebound.append(change)
                refusal = adaptation_refusal(exercise)
                procedure_adapted = applicability == "declared_not_applicable"
                exercise["instructions"] = instruction
                exercise["registry_provenance"] = {
                    "registry_id": row.exercise_id,
                    "registry_version": getattr(row, "registry_version", None),
                    "registry_content_sha256": getattr(row, "registry_content_sha256", None),
                    "dose_review_binding": getattr(row, "dose_review_binding", None),
                    "instructions": state,
                    "instructions_language": target_language or "en",
                    "instructions_applicability": applicability,
                    # The sentences of the reviewed procedure this Patient's facts make
                    # untrue, for the doctor's review of the adaptation.
                    **({"instruction_conflicts": list(exercise.get("instruction_conflicts") or [])}
                       if applicability == "declared_not_applicable" else {}),
                    **({"adaptation_refusal": refusal} if refusal else {}),
                    "catalogue_evidence_source": str(getattr(row, "evidence_source", None) or "") or None,
                    "catalogue_evidence_level": str(getattr(row, "evidence_level", None) or "") or None,
                }
                if not include_media:
                    continue
            if not include_media:
                continue
            exercise["exercise_id"] = row.exercise_id if row is not None else None
            exercise["origin"] = "registry" if row is not None else "ai_suggested"
            exercise["ai_suggested"] = row is None
            admitted: dict[str, Any] | None = None
            held_for_adaptation: dict[str, Any] | None = None
            refused = ""
            if row is None:
                state, url, reason = (
                    "DOCTOR_MAY_ADD",
                    None,
                    "no canonical registry entry is bound to this authored task",
                )
            elif str(row.video_status or "") == "not_required":
                state, url, reason = (
                    "NOT_REQUIRED",
                    None,
                    "the registry states this movement needs no demonstration",
                )
            elif row.has_verified_video and row.video_url and recorded_review(getattr(row, "video_content_review", None)):
                # The reviewed association is real; the raw address is not an
                # asset. Only a server-admitted managed object binds (its
                # job-scoped managed path, never the catalogue address).
                #
                # OWNER MEDIA RULE 1 (2026-10-11), ROOT V1: an approved internal
                # library video is BOUND at generation and released to the
                # patient by the doctor's plan approval - no per-exercise
                # confirmation. It used to stay DOCTOR_MAY_ADD "awaiting the
                # doctor's confirmation" even when admitted, so not one of the
                # 959 reviewed videos could reach a patient without a second,
                # per-exercise doctor action.
                admitted, refused = _admitted_media((managed_media or {}).get(path), row, exercise)
                # WHAT THE VIDEO WAS REVIEWED FOR IS THE REGISTRY'S PROCEDURE (Q4). The admission fingerprint is
                # this exercise's own, so it can only say the exercise did not change between two binds. A
                # patient adaptation departs from the reviewed procedure at sentences a fact makes untrue, and
                # the video still shows them: it is offered to the doctor as a preview, never released by plan
                # approval alone. Video-only: the exercise and its adaptation stay in the plan.
                held_for_adaptation = admitted if admitted is not None and procedure_adapted else None
                if held_for_adaptation is not None:
                    admitted = None
                    refused = NATIVE_MEDIA_CONFIRMATION_REQUIRED
                state, url, reason = (
                    ("BOUND", admitted["url"], LIBRARY_BOUND_REASON)
                    if admitted is not None
                    else ("DOCTOR_MAY_ADD", None, ADAPTED_PROCEDURE_VIDEO_REASON)
                    if held_for_adaptation is not None
                    else ("DOCTOR_MAY_ADD", None, _NATIVE_MEDIA_REASONS[refused])
                )
            else:
                # The registry's internal video_status ('placeholder',
                # 'verified') is the operator's word, never the doctor's (RG-6).
                state, url, reason = (
                    "DOCTOR_MAY_ADD",
                    None,
                    "registry video awaiting the doctor's confirmation for this plan"
                    if getattr(row, "video_review_candidate_url", None)
                    else "the registry holds no reviewed demonstration for this exercise",
                )
            # THE DELIVERED VOCABULARY, ON THE DELIVERED FIELDS.
            #
            # The plan the doctor and patient read already has `video_url` and a
            # `media_state` of available / not_required / unavailable. Writing
            # this module's own three names onto it would produce an artifact
            # the plan model rejects and the screen cannot render, so the
            # binding speaks the delivered language here and keeps its own
            # richer distinction in the ledger below — where DOCTOR_MAY_ADD says
            # what "unavailable" does not: that a doctor can still supply one.
            exercise["video_url"] = url
            exercise["media_state"] = (
                AWAITING_CONFIRMATION
                if state == "DOCTOR_MAY_ADD"
                and row is not None
                and (held_for_adaptation is not None or getattr(row, "video_review_candidate_url", None))
                else _DELIVERED_MEDIA_STATE[state]
            )
            exercise["has_video"] = bool(url)
            bindings.append(
                {
                    "claim_path": path,
                    "registry_id": registry_id or None,
                    "registry_version": getattr(row, "registry_version", None),
                    "registry_content_sha256": getattr(row, "registry_content_sha256", None),
                    "media_state": state,
                    "video": url,
                    "reason": reason,
                }
            )
            if row is not None:
                bindings[-1]["registry_provenance"] = dict(exercise["registry_provenance"])
            if row is not None:
                # Whether the registry recorded this exercise's safety fields
                # (audit 2026-10-06, P6): unknown stays apart from "none" in
                # the result, as it does for the model.
                bindings[-1]["safety_metadata_recording"] = safety_metadata_recording(row)
            if row is not None and admitted is not None:
                from app.features.plan_generation.application.media_binding import exercise_fingerprint
                # The managed object is the plan's only demonstration identity;
                # the reviewed source address stays in the server records, never
                # in a field a client could play.
                bindings[-1].update(
                    preview_candidate_url=admitted["url"],
                    media_asset_id=str(admitted["asset_id"]),
                    managed_object_id=str(admitted["managed_object_id"]),
                    # Review identity without its source address.
                    registry_review_digest=registry_review_digest(row.video_content_review),
                    bound_exercise_fingerprint=exercise_fingerprint(exercise),
                    lifecycle=LIBRARY_BOUND,
                    release=RELEASED_BY_PLAN_APPROVAL,
                    reason_code=LIBRARY_VIDEO_BOUND,
                )
            elif row is not None and held_for_adaptation is not None:
                bindings[-1].update(
                    preview_candidate_url=held_for_adaptation["url"],
                    media_asset_id=str(held_for_adaptation["asset_id"]),
                    managed_object_id=str(held_for_adaptation["managed_object_id"]),
                    registry_review_digest=registry_review_digest(row.video_content_review),
                    reason_code=refused,
                    procedure_adapted=True,
                )
            elif row is not None and refused:
                bindings[-1]["reason_code"] = refused
            elif row is not None and getattr(row, "video_review_candidate_url", None):
                bindings[-1]["preview_candidate_url"] = row.video_review_candidate_url
                bindings[-1]["reason_code"] = "REGISTRY_MEDIA_CONTENT_REVIEW_REQUIRED"
    # Amount authority is independent of media and instruction adaptation. Bind
    # it on both the pre-VERIFY and final paths, from the offered snapshot only.
    # An excluded amount is refused here unless the caller defers it to the
    # verifier (`defer_amount_conflicts`, A3).
    from app.domain.amount_requirement import bind_registry_requirement
    for phase in plan.get("phases") or []:
        for exercise in phase.get("exercises") or []:
            identifier = exercise.get("exercise_id") or exercise.get("registry_id")
            bind_registry_requirement(exercise, registry.get(identifier), judge_amount=not defer_amount_conflicts)
    return plan, bindings, rebound


def with_reviewed_subject_names(findings: Iterable[dict[str, Any]], plan: Mapping[str, Any],
                                registry: Mapping[str, RegistryExercise]) -> None:
    """Each finding about a registry exercise carries the row's reviewed name in the presentation languages.

    Paths are authored addresses (`subjects`), so the authored plan resolves them. A row that names no reviewed text
    in a language has no entry for it: nothing is synthesized."""
    for finding in findings:
        subjects = finding.get("subjects") if isinstance(finding, dict) else None
        if not isinstance(subjects, dict):
            continue
        for path, subject in subjects.items():
            match = re.match(r"phases\.(\d+)\.exercises\.(\d+)", str(path))
            if match is None or not isinstance(subject, dict):
                continue
            try:
                exercise = plan["phases"][int(match[1])]["exercises"][int(match[2])]
            except (KeyError, IndexError, TypeError):
                continue
            row = registry.get(str(exercise.get("exercise_id") or exercise.get("registry_id") or ""))
            if row is None:
                continue
            names = {language: name for language in ("en", "ru", "uz", "uz-cyrl")
                     if (name := registry_display_name(row, language))}
            if names:
                subject["names"] = names


def registry_binding_problems(plan: Mapping[str, Any]) -> list[str]:
    """Validate server-bound identity and explicit media, including external work.

    The catalogue is a subset: independently verified external exercises can
    reach doctor review without a canonical companion. Every exercise states
    whether it is canonical or authored; external work cannot impersonate a
    registry ID. Clinical support is enforced before this structural boundary.

    Fails CLOSED on the verdict: only the author's own abstention
    (`ABSTAINING_PLAN_VERDICTS`) is exempt, because an abstaining plan carries
    no phases by contract. Anything else -- proceed, caution, a missing
    verdict, or a value nothing here names -- is graded. A pipeline caller
    only ever reaches this with proceed/caution (`_run` checks
    `disposition == "PROCEED"` first), so the wider net matters for a direct
    caller of this pure function, not for production behaviour.
    """
    if str(plan.get("verdict") or "").lower() in ABSTAINING_PLAN_VERDICTS:
        return []
    problems: list[str] = []
    phases = [phase for phase in plan.get("phases") or [] if isinstance(phase, dict)]
    for index, phase in enumerate(phases):
        exercises = [e for e in phase.get("exercises") or [] if isinstance(e, dict)]
        for position, exercise in enumerate(exercises):
            origin = exercise.get("origin")
            registry_id = exercise.get("exercise_id")
            if (
                origin not in {"registry", "ai_suggested"}
                or (origin == "registry" and not registry_id)
                or (origin == "ai_suggested" and registry_id is not None)
            ):
                problems.append(f"phases.{index}.exercises.{position} has inconsistent exercise identity")
            if exercise.get("media_state") not in DELIVERED_MEDIA_STATES:
                problems.append(f"phases.{index}.exercises.{position} states no media_state")
    if not any(phase.get("exercises") for phase in phases):
        problems.append("the plan prescribes no exercise")
    return problems


_DOSE_RANGE_FIELDS: tuple[tuple[str, str], ...] = (
    ("sets", "sets"),
    ("reps", "reps"),
    ("hold_seconds", "hold"),
    ("duration_minutes", "duration"),
    ("duration_seconds", "duration"),
    ("days_per_week", "days"),
    ("sessions_per_day_min", "sessions_per_day"),
    ("sessions_per_day_max", "sessions_per_day"),
    ("sessions_per_week_min", "sessions_per_week"),
    ("sessions_per_week_max", "sessions_per_week"),
    ("rest_seconds", "rest"),
)


# A REFUSED REGISTRY EXERCISE IS THE DOCTOR'S DRAFT, NOT A LOST PLAN.
#
# The exercise is one verification leaf, so a verdict against the author's
# advisory prose inside it (a "stop above 3/10" threshold, a generic "do not
# perform with new swelling", "agree with the physician before progressing")
# used to withhold the whole exercise, whose identity and dose the registry
# row itself supports. Staging job 00bdaa68 (2026-09-29) lost all three
# registry exercises that way and failed "exercises is empty"; job f877d26c
# lost its only one to INSUFFICIENT_INFORMATION before the repair could run.
# For an exercise bound to a registry row with a dose inside the row's range,
# an UNSUPPORTED, INSUFFICIENT_INFORMATION or unanswered verdict now withholds
# the author's advisory fields and keeps the exercise as a draft the doctor
# confirms before approval (approval_use_case). A refuted exercise
# (CONTRADICTED, PATIENT_FACT_MISMATCH, REGISTRY_MISMATCH, POLICY_VIOLATION,
# NOT_APPLICABLE), an out-of-range dose, or an exercise with no registry row
# is removed exactly as before.
EXERCISE_DRAFT_WITHHELD_FIELDS: tuple[str, ...] = (
    "notes",
    "progression",
    "regression",
    "instructions",
)
# THE AUTHOR'S SAFETY PROSE IS NEVER ERASED BY A DRAFT (Fable, FABLE-C41-AUDIT F2, CRITICAL;
# staging run on 762eccf9, 2026-10-18: 7 of 8 delivered en exercises and 3 of 5 ru lost their
# precautions, monitoring and stop rules - "keep the right arm below the point where abduction
# beyond 90 degrees causes pain", "stop if the right knee buckles", the desaturation stop rule
# and oximeter monitoring on COPD interval training - because every registry exercise whose
# row records no frequency was judged UNSUPPORTED and drafted; the engine then reported the
# safety content as missing). A draft withholds advisory prose the doctor confirms; the
# contraindications, precautions, monitoring and pain threshold the author wrote for THIS
# patient stay with the exercise, marked for review like the rest of the draft.
EXERCISE_DRAFT_KEPT_SAFETY_FIELDS: tuple[str, ...] = (
    "contraindications",
    "precautions",
    "monitoring",
    "stop_if_pain_exceeds",
)


_DRAFTABLE_VERDICTS = frozenset({"UNSUPPORTED", "INSUFFICIENT_INFORMATION", "NO_VERDICT"})


def _dose_registry_supported(exercise: Mapping[str, Any], row: RegistryExercise) -> bool:
    """True only when every prescribed dimension has comparable recorded support."""
    return dose_support_state(dose_comparison(exercise, row)) == "SUPPORTED"


def draft_exercise(
    exercise: Mapping[str, Any], *, registry_instruction: str | None = None
) -> dict[str, Any]:
    """The exercise with the author's advisory prose withheld; identity and dose kept.

    `registry_instruction` is the registry row's own stored "how to perform"
    text in the plan's language. It is server-owned, bound before verification
    and judged by the verifier as what the patient reads, so a draft keeps it:
    only an author-written instruction (no stored text) is withheld.
    """
    drafted = dict(exercise)
    for key in EXERCISE_DRAFT_WITHHELD_FIELDS:
        if key not in drafted:
            continue
        if key == "instructions" and registry_instruction:
            drafted[key] = registry_instruction
            continue
        drafted[key] = None if key == "instructions" else ""
    return drafted


def _refusal_class(path: str, verdicts: Sequence[Mapping[str, Any]]) -> str:
    """The strongest refusal of `path` and its parts: one that is not a gap in support outranks any that is, in any
    row order. Verdict order is arrival order, not authority: taking the last row delivered a CONTRADICTED exercise as
    a soft draft when an UNSUPPORTED row happened to follow it (07-verify #0). A part counts because verification
    promotes at most one descendant to a unit, so under typed needs a CONTRADICTED part beside the exercise's own row
    never reached this path (challenge B6). A purely citation objection on a part is not content (verification)."""
    def stated(row: Mapping[str, Any]) -> str:
        # A contradictory row is normalized to INSUFFICIENT_INFORMATION (recommendation_coverage), raw verdict retained:
        # the verifier's own refusal still classes it, or a CONTRADICTED with inconsistent states reads as a gap.
        raw = ((row.get("_coverage_refusal") or {}).get("raw_verdict") or {}).get("verdict")
        return str(raw if raw and raw != "SUPPORTED" else row.get("verdict") or "")

    def counted(row: Mapping[str, Any]) -> bool:
        claim, verdict = str(row.get("claim_path") or ""), stated(row)
        if verdict in {"", "SUPPORTED"}:
            return False
        if claim == path:
            return True
        return claim.startswith(path + ".") and not (
            verdict in _CITATION_SCOPE_VERDICTS and _provenance_only(row.get("reason_codes")))

    refused = [stated(row) for row in verdicts if counted(row)]
    hard = sorted(verdict for verdict in refused if verdict not in _DRAFTABLE_VERDICTS)
    if hard:
        return hard[0]
    return sorted(refused)[0] if refused else "NO_VERDICT"


def draftable_exercise_refusals(
    plan: Any,
    registry: Mapping[str, RegistryExercise],
    verdicts: Sequence[Mapping[str, Any]],
    refused: Iterable[str],
    reasons: Mapping[str, str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Which refused exercise paths can be delivered as doctor drafts, and why.

    A repair the recheck found to CONTRADICT a verified neighbour is a
    refutation, not a gap in support, and stays withheld.
    """
    drafts: dict[str, dict[str, Any]] = {}
    if not isinstance(plan, dict):
        return drafts
    for path in refused:
        if not re.fullmatch(r"phases\.\d+\.exercises\.\d+", path):
            continue
        if "CONTRADICTS" in str((reasons or {}).get(path) or ""):
            continue
        _, phase_index, _, exercise_index = path.split(".")
        phases = plan.get("phases") or []
        if int(phase_index) >= len(phases):
            continue
        exercises = (phases[int(phase_index)] or {}).get("exercises") or []
        if int(exercise_index) >= len(exercises):
            continue
        exercise = exercises[int(exercise_index)]
        if not isinstance(exercise, dict):
            continue
        registry_id = str(exercise.get("exercise_id") or exercise.get("registry_id") or "")
        row = registry.get(registry_id) if registry_id else None
        if row is None:
            continue
        comparison = dose_comparison(exercise, row)
        if dose_support_state(comparison) == "CONTRADICTED":
            continue
        verdict = _refusal_class(path, verdicts)
        if verdict not in _DRAFTABLE_VERDICTS:
            continue
        drafts[path] = {
            "registry_id": row.exercise_id,
            "verdict": verdict,
            # Unknown registry quantities remain explicitly unverified doctor
            # proposals, not registry-certified doses. The existing content-bound
            # draft confirmation/approval gate still applies to the whole exercise.
            "registry_dose_support": dose_support_state(comparison),
            "dose_comparison": comparison,
            "withheld_fields": [
                key
                for key in EXERCISE_DRAFT_WITHHELD_FIELDS
                if key in exercise and exercise.get(key) not in (None, "", [], {})
            ],
        }
    return drafts


def _exact(value: Any) -> Fraction | None:
    """A prescribed amount or a registry bound (number or canonical decimal text) as an exact fraction."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return Fraction(str(value).strip())
    except (ValueError, ZeroDivisionError):
        return None


def _bound_text(value: Any) -> str:
    return value if isinstance(value, str) else f"{value:g}"


def registry_support_statements(
    plan: Any, registry: Mapping[str, RegistryExercise]
) -> list[dict[str, Any]]:
    """The REGISTRY support row for every exercise bound to a registry row.

    THE SERVER KNOWS THE REGISTRY; IT DOES NOT PAY THE AUTHOR TO REPEAT IT.
    Every one of the 155 registry-bound exercises in 61 staging plans carried
    an author statement saying the dose sits within the registry's range,
    5.5% of the author's output (2026-09-29). The row and the prescribed dose
    are both in the server's hands, so the comparison is made here, stated as
    fact either way, and attached to the exercise leaf as support. The
    verifier still judges the leaf; an out-of-range dose is reported, never
    hidden. The author's own statement for a registry exercise, when it writes
    one, carries only what is specific to this Patient.
    """
    def _num(value: Any) -> int | float | None:
        if isinstance(value, bool):
            return None
        if isinstance(value, (int, float)):
            return value
        if isinstance(value, str):
            match = re.search(r"\d+(?:[.,]\d+)?", value)
            if match:
                return float(match.group(0).replace(",", "."))
        return None

    rows: list[dict[str, Any]] = []
    if not isinstance(plan, dict):
        return rows
    for phase_index, phase in enumerate(plan.get("phases") or []):
        if not isinstance(phase, dict):
            continue
        for exercise_index, exercise in enumerate(phase.get("exercises") or []):
            if not isinstance(exercise, dict):
                continue
            registry_id = str(exercise.get("exercise_id") or exercise.get("registry_id") or "")
            row = registry.get(registry_id) if registry_id else None
            if row is None:
                continue
            prescribed = []
            ranges = row.dosage_ranges if isinstance(row.dosage_ranges, Mapping) else {}
            for field_name, _ in _DOSE_RANGE_FIELDS:
                value = _num(exercise.get(field_name))
                if value is None:
                    continue
                prescribed.append(f"{field_name} {exercise.get(field_name)}")
            frequency = str(exercise.get("frequency") or "").strip()
            if frequency:
                prescribed.append(f"frequency {frequency}")
            stated_range = (
                # not a dose source: a bulk placeholder awaiting physician review (owner decision 2026-11-12)
                "an unreviewed placeholder pending physician review, not a source for this dose"
                if is_unreviewed_placeholder(row)
                else ", ".join(f"{key} {value}" for key, value in sorted(ranges.items()) if value not in (None, ""))
            )
            defaults = ", ".join(
                f"{label} {value}"
                for label, value in (
                    ("default sets", row.default_sets),
                    ("default reps", row.default_reps),
                    ("default hold", row.default_hold),
                    ("default frequency", row.default_frequency),
                )
                if value not in (None, "")
            )
            comparison = dose_comparison(exercise, row)
            state = dose_support_state(comparison)
            supported = state == "SUPPORTED"
            from app.domain.amount_requirement import registry_requirement
            requirement = registry_requirement(row)
            # One comparison owns both text and state, including unit conversion.
            outside = []
            for field, item in comparison.items():
                if item["state"] != "CONTRADICTED":
                    continue
                if item.get("reason") == "reviewed_amount_not_required":
                    outside.append(f"{field} {exercise[field]} contradicts the reviewed amount requirement")
                    continue
                if field == "cadence_form":
                    outside.append(f"cadence_form {exercise[field]} against {item['source_text']!r}")
                    continue
                # Bounds arrive as numbers, or (duration_seconds) as exact decimal strings: compared exactly as
                # fractions, never number against text (a TypeError there stopped a whole generation).
                value = _exact(exercise[field])
                low, high = _exact(item.get("min")), _exact(item.get("max"))
                if value is None:
                    outside.append(f"{field} {exercise[field]} is outside the registry range")
                    continue
                if low is not None and value < low:
                    outside.append(f"{field} {exercise[field]} < {_bound_text(item['min'])}")
                if high is not None and value > high:
                    outside.append(f"{field} {exercise[field]} > {_bound_text(item['max'])}")
            if state == "CONTRADICTED":
                verdict = "prescribed dose outside the registry range: " + "; ".join(outside)
            elif is_unreviewed_placeholder(row):
                # NOT A DOSE SOURCE (owner decision 2026-11-12): the row's only range is a bulk placeholder awaiting
                # physician review. The dose stands only on a source in the supplied context; otherwise it is the
                # author's proposal for the doctor to confirm. Nothing here may read as registry endorsement.
                verdict = (
                    "this registry row records no reviewed dose; its range is an unreviewed placeholder pending "
                    "physician review and supports no dose. Each prescribed parameter stands only where an accepted "
                    "patient fact or a supplied evidence passage states it for this exercise; otherwise it is a "
                    "proposal for the doctor to confirm"
                )
            elif state == "UNKNOWN":
                unrecorded = [field for field, item in comparison.items() if item["state"] == "UNKNOWN"]
                # An unrecorded registry dimension is a registry gap, not a refusal of the
                # exercise (Fable C41 F2). It is not a licence either (CAD-1): the text told the
                # verifier to judge those dimensions "on clinical grounds", and job 95f65f8f
                # delivered a cadence no source stated. Each numeric parameter is now its own
                # question (claim_paths._numeric_dose_leaves). UNKNOWN means only that the server
                # found no comparable NUMBER: the row's own words (its default frequency or dose
                # text, quoted in this sentence and in registry_candidates) can still state the
                # parameter, as can an accepted fact or a supplied evidence passage.
                verdict = (
                    "the server found no comparable numeric registry quantity for "
                    + ", ".join(unrecorded)
                    + "; each of those stands only where a source in the supplied context states that "
                    "parameter for this exercise: this registry row's own stated text, an accepted "
                    "patient fact or a supplied evidence passage; the recorded numeric dimensions are "
                    "within the registry range"
                )
            elif ranges and prescribed:
                verdict = "prescribed dose within the registry range"
            elif prescribed:
                verdict = "the registry row states no dosage range; prescribed dose compared to its defaults"
            else:
                verdict = "no numeric dose prescribed"
            text = (
                f"Registry {row.exercise_id} ({row.canonical_name}): prescribed "
                + (", ".join(prescribed) or "no numeric dose")
                + "; registry range "
                + (stated_range or "not stated")
                + (f"; {defaults}" if defaults else "")
                + f"; {verdict}."
                + (f" Reviewed amount requirement: {requirement}. This concerns amount only; "
                   "cadence, instructions, narrative amount claims, safety and clinical fit still require verification."
                   if requirement is not None else "")
                + " Dimension checks: " + "; ".join(
                    f"{field} {item['state']}" for field, item in comparison.items()
                ) + "."
                # SPEC-FORCE-MATCH: the dose comparison says nothing about fit;
                # the need the exercise names is stated for the verifier to judge.
                + (
                    f" Offered for need {exercise.get('need_id')}; whether it fits that need is not "
                    "established by the registry."
                    if exercise.get("need_id") else ""
                )
            )
            rows.append(
                {
                    "claim_path": f"phases.{phase_index}.exercises.{exercise_index}",
                    "text": text,
                    "provenance": {"channel": "REGISTRY", "registry_id": row.exercise_id},
                    # THE ROW SAYS WHAT ITS TEXT SAYS (ledger C1-6). It was
                    # SUPPORTED even when its own text read "prescribed dose
                    # outside the registry range", so the leaf claim carried a
                    # registry endorsement of a dose the registry does not
                    # stand behind. The same rule that decides a registry draft
                    # (_dose_registry_supported) decides this state.
                    "support_state": "SUPPORTED" if supported else "UNSUPPORTED",
                    "dose_comparison": comparison,
                    "amount_requirement": requirement,
                    **(
                        {}
                        if supported
                        else {"missing_support": [
                            f"{field}: {item['state']} registry dose support"
                            for field, item in comparison.items() if item["state"] != "SUPPORTED"
                        ] or ["no comparable registry dose prescribed"]}
                    ),
                    "server_built": True,
                }
            )
    return rows
