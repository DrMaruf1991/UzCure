"""Pure binding rules for clinician-confirmed exercise demonstrations."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit

from app.features.plan_generation.domain import Exercise

_PATH = re.compile(r"^phases\.(\d+)\.exercises\.(\d+)$")
_MEDIA_FIELDS = {"video_url", "video", "has_video", "video_source", "media_state", "media_asset_id"}
CANONICAL_MEDIA_IDENTITY = 'canonical_media_occurrence/1'


def managed_media_path(value: str) -> str | None:
    """Stable persisted asset identity, independent of the deployment hostname."""
    try:
        url = urlsplit(value)
        if (
            url.scheme not in ("", "http", "https")
            or url.query
            or url.fragment
            or url.username
            or url.password
        ):
            return None
        match = re.search(
            r"/api/plans/jobs/[A-Za-z0-9-]{1,64}/media/[A-Za-z0-9-]{1,64}/content$", url.path
        )
        return match[0] if match else None
    except ValueError:
        return None


def exercise_at(result: dict[str, Any], path: str) -> dict[str, Any] | None:
    match = _PATH.fullmatch(path)
    if not match:
        return None
    try:
        exercise = result["phases"][int(match[1])]["exercises"][int(match[2])]
        return exercise if isinstance(exercise, dict) else None
    except (KeyError, IndexError, TypeError):
        return None


def exercise_fingerprint(exercise: dict[str, Any]) -> str:
    # Match the persisted exercise and its public read projection, including
    # default-valued fields, without depending on stripped registry internals.
    # REG-2 text provenance is excluded too, so fingerprints stored before it
    # existed still match the same exercise.
    from app.features.plan_generation.domain.entities import PROVENANCE_ONLY_EXERCISE_FIELDS

    clinical = Exercise.model_validate(exercise).model_dump(
        exclude=_MEDIA_FIELDS | {"exercise_id", "ai_suggested"} | PROVENANCE_ONLY_EXERCISE_FIELDS
    )
    return hashlib.sha256(
        json.dumps(clinical, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def canonical_media_occurrence(result: dict[str, Any], path: str, exercise: dict[str, Any], *, canonical_english: bool = False) -> dict[str, Any] | None:
    """Resolve an exact current full/public locale occurrence to its canonical row.

    Keep text in the clinical fingerprint: changing wording is still an edit.
    A translation acquires canonical identity only through the current complete
    presentation contract and exact equality with its materialized occurrence.
    """
    from .presentation_authority import active_contract
    from .plan_presentations import materialize_presentation
    from app.features.plan_generation.domain.entities import public_exercise_projection

    language = result.get("output_language")
    contract = active_contract(result)
    if language in {"ru", "uz", "uz-cyrl"} or (language == 'en' and canonical_english):
        if contract is None:
            meta = result.get("__meta") or {}
            artifact = meta.get("artifact") or {}
            # Historical plans used their own unchanged language fingerprint.
            # That is not canonical translation authority. A declared but
            # malformed current master must never fall back to that path.
            if "clinical_master" in meta or "clinical_master" in artifact:
                return None
            return exercise
        master, views = contract
        try:
            if views.get("master_revision") != master.get("revision"):
                return None
            row = (views.get("presentations") or {}).get(language) or {}
            displayed = materialize_presentation(master, row, expected_language=language)
            expected = exercise_at(displayed, path)
            if expected is None:
                return None
            # Normalize ONLY the authoritative expected occurrence. Normalizing
            # caller data first could discard unknown or injected fields.
            public = public_exercise_projection(Exercise.model_validate(expected).model_dump(mode="json"))
            if exercise != expected and exercise != public:
                return None
            canonical = exercise_at(master.get("plan") or {}, path)
            return canonical
        except (ValueError, KeyError, TypeError, IndexError):
            return None
    return exercise


def _media_exercise_fingerprint(result: dict[str, Any], path: str, exercise: dict[str, Any], *, canonical_english: bool = False) -> str | None:
    try:
        canonical = canonical_media_occurrence(result, path, exercise, canonical_english=canonical_english)
        return exercise_fingerprint(canonical) if canonical is not None else None
    except (ValueError, TypeError):
        return None


def confirmed_media(result: dict[str, Any], path: str, exercise: dict[str, Any]) -> bool:
    """Whether `exercise` carries a demonstration its plan's approval may publish.

    Two authorities, one rule each:
    * the Doctor's explicit confirmation of a previewed asset for this exact
      exercise (`__meta.confirmed_media`, media_service.confirm_preview);
    * an approved internal LIBRARY video bound at generation
      (`library_binding`): owner media rule 1 - it is released by the doctor's
      plan approval, with no per-exercise confirmation.
    Both are matched by managed URL and the exercise's clinical fingerprint, so
    an edited exercise never carries a video confirmed for other content.
    """
    binding = ((result.get("__meta") or {}).get("confirmed_media") or {}).get(path)
    doctor_candidate = (
        isinstance(binding, dict)
        and binding.get("asset_id")
        and binding.get("url") == exercise.get("video_url")
        and binding.get('exercise_identity_contract') in (None, CANONICAL_MEDIA_IDENTITY)
    )
    library = library_binding(result, path)
    library_candidate = (
        library is not None
        and str(exercise.get("video_url") or "") == library["preview_candidate_url"]
    )
    if not doctor_candidate and not library_candidate:
        return False
    fingerprint = _media_exercise_fingerprint(result, path, exercise,
        canonical_english=bool(doctor_candidate and binding.get('exercise_identity_contract') == CANONICAL_MEDIA_IDENTITY))
    if fingerprint is None:
        return False
    return bool(
        (doctor_candidate and binding.get("exercise_fingerprint") == fingerprint)
        or (library_candidate and library.get("bound_exercise_fingerprint") == fingerprint)
    )


def library_binding(result: dict[str, Any], path: str) -> dict[str, Any] | None:
    """The server's BOUND library-video ledger entry at `path`, released by plan approval, or None."""
    from app.features.plan_generation.application.pipeline.registry_binding import (
        LIBRARY_VIDEO_BOUND,
        RELEASED_BY_PLAN_APPROVAL,
    )

    for binding in ((result.get("__meta") or {}).get("safety") or {}).get("media_bindings") or []:
        if (
            isinstance(binding, dict)
            and binding.get("claim_path") == path
            and binding.get("media_state") == "BOUND"
            and binding.get("release") == RELEASED_BY_PLAN_APPROVAL
            and binding.get("reason_code") == LIBRARY_VIDEO_BOUND
            and binding.get("media_asset_id")
            and managed_media_path(str(binding.get("preview_candidate_url") or "")) is not None
        ):
            return binding
    return None


def published_media_change(result: dict[str, Any], projected: dict[str, Any]) -> tuple[dict, dict]:
    """The videos approval would PUBLISH, before and after the current review
    projection: (before, after) by exercise path.

    Only a Doctor-confirmed asset reaches a patient (plan_writer
    _media_for_exercise); an unconfirmed address never does, and the projection
    strips it whatever the reviews say. Comparing every raw address therefore
    refused EVERY plan holding one - approval re-materializes the body from the
    clinical master after the doctor's "accept without video" answer, so the
    raw address returns - and the refusal could never clear (candidate04
    MEDIA_REVIEW_CHANGED; diag: binding accepted_without_video=True, raw URL
    present). A change to a video that WOULD be published is still refused.
    """
    def exercises(body: dict[str, Any]):
        for pi, phase in enumerate(body.get("phases") or []):
            for ei, exercise in enumerate((phase or {}).get("exercises") or []):
                yield f"phases.{pi}.exercises.{ei}", exercise or {}

    before = {
        path: str(exercise.get("video_url") or "")
        for path, exercise in exercises(result)
        if str(exercise.get("video_url") or "").strip() and confirmed_media(result, path, exercise)
    }
    after_all = {path: str(exercise.get("video_url") or "") for path, exercise in exercises(projected)}
    return before, {path: after_all.get(path, "") for path in before}


def _managed_preview_review_changed(result: dict[str, Any], path: str, current_reviews: dict | None) -> bool:
    """Close a managed registry preview whose clinical review is no longer current.

    The preview was admitted against one recorded review (its digest is in the
    ledger, never its source address). A withdrawn or changed review leaves the
    exercise without that demonstration, with the exact reason. Without the
    current reviews (None) nothing is concluded here; the content and
    confirmation boundaries recheck the review on every use.
    """
    if current_reviews is None:
        return False
    from app.features.plan_generation.application.pipeline.registry_binding import registry_review_digest

    bindings = ((result.get("__meta") or {}).get("safety") or {}).get("media_bindings") or []
    for binding in bindings:
        if (
            isinstance(binding, dict)
            and binding.get("claim_path") == path
            and binding.get("media_asset_id")
            and binding.get("registry_review_digest")
            and binding.get("accepted_without_video") is not True
        ):
            current = current_reviews.get(binding.get("registry_id"))
            if current is not None and registry_review_digest(current) == binding["registry_review_digest"]:
                return False
            for field in ("preview_candidate_url", "media_asset_id", "managed_object_id"):
                binding.pop(field, None)
            binding.update(
                media_state="DOCTOR_MAY_ADD",
                reason_code="NATIVE_MEDIA_REVIEW_CHANGED",
                reason="the demonstration's clinical review changed; it is not attached",
            )
            return True
    return False


def _confirmed_native_review_changed(result: dict[str, Any], path: str, current_reviews: dict | None) -> bool:
    """Detach a confirmed registry demonstration whose clinical review is no longer current.

    The Doctor confirmed the managed object against one recorded registry review
    (its digest in `__meta.confirmed_media`, media_service.confirm_preview). A
    withdrawn or changed review means that demonstration is no longer reviewed
    for the exercise: the patient's content route already refuses it
    (media_routes._native_descriptor), so approval must not publish it either.
    The confirmation stops answering the question and the question reopens
    with the exact reason. A plan-scoped confirmation (no registry review) is
    the Doctor's own and is untouched. Without the current reviews (None)
    nothing is concluded here.
    """
    if current_reviews is None:
        return False
    confirmations = (result.get("__meta") or {}).get("confirmed_media") or {}
    record = confirmations.get(path)
    if not isinstance(record, dict) or not record.get("registry_review_digest"):
        library = library_binding(result, path)
        if library is None or not library.get("registry_review_digest"):
            return False
        # A library video bound at generation is released by the plan approval
        # only while its recorded clinical review is still the current one.
        from app.features.plan_generation.application.pipeline.registry_binding import registry_review_digest

        current = current_reviews.get(library.get("registry_id"))
        if current is not None and registry_review_digest(current) == library["registry_review_digest"]:
            return False
        for field in ("preview_candidate_url", "media_asset_id", "managed_object_id", "release", "lifecycle"):
            library.pop(field, None)
        library.update(
            media_state="DOCTOR_MAY_ADD", video=None,
            reason_code="NATIVE_MEDIA_REVIEW_CHANGED",
            reason="the demonstration's clinical review changed; it is not attached",
        )
        return True
    from app.features.plan_generation.application.pipeline.registry_binding import registry_review_digest

    current = current_reviews.get(record.get("registry_exercise_id"))
    if current is not None and registry_review_digest(current) == record["registry_review_digest"]:
        return False
    confirmations.pop(path, None)
    bindings = result.setdefault("__meta", {}).setdefault("safety", {}).setdefault("media_bindings", [])
    binding = next((b for b in bindings if isinstance(b, dict) and b.get("claim_path") == path), None)
    if binding is None:
        binding = {"claim_path": path, "registry_id": record.get("registry_exercise_id")}
        bindings.append(binding)
    for field in ("preview_candidate_url", "media_asset_id", "managed_object_id", "accepted_without_video"):
        binding.pop(field, None)
    binding.update(
        media_state="DOCTOR_MAY_ADD",
        reason_code="NATIVE_MEDIA_REVIEW_CHANGED",
        reason="the demonstration's clinical review changed; it is not attached",
    )
    return True


def project_media_authority(result: dict[str, Any], current_reviews: dict | None = None) -> dict[str, Any]:
    """Reopen historical unreviewed media without losing its preview address.

    This read/approval projection is not a clinical approval and never mutates
    the stored generation artifact. Exact Doctor confirmations remain valid.
    """
    from copy import deepcopy
    projected = deepcopy(result)
    for pi, phase in enumerate(projected.get("phases") or []):
        for ei, exercise in enumerate(phase.get("exercises") or []):
            path = f"phases.{pi}.exercises.{ei}"
            url = str(exercise.get("video_url") or "").strip()
            if not url:
                if _managed_preview_review_changed(projected, path, current_reviews):
                    exercise["media_state"] = "unavailable"
                    continue
                # A plan stored before the awaiting-confirmation state (RG-6)
                # reads in today's vocabulary: an open question about a
                # registry video is that state, never "no video".
                if awaiting_registry_confirmation(projected, path):
                    exercise["media_state"] = AWAITING_CONFIRMATION
                continue
            if confirmed_media(projected, path, exercise):
                if _confirmed_native_review_changed(projected, path, current_reviews):
                    exercise.update(video_url="", has_video=False, media_state="unavailable")
                    exercise.pop("video_source", None)
                    exercise.pop("media_asset_id", None)
                continue
            safety = projected.setdefault("__meta", {}).setdefault("safety", {})
            bindings = safety.setdefault("media_bindings", [])
            binding = next((b for b in bindings if isinstance(b, dict) and b.get("claim_path") == path), None)
            # A registry catalogue address is never a demonstration by itself,
            # however its row was reviewed (P3 native gateway root): only a
            # Doctor-confirmed managed asset above stays attached. A stored
            # BOUND raw address reopens as the Doctor's question below.
            # A historical URL without server-owned registry provenance must
            # not become an external suggestion in the Doctor's Add Video box.
            registry_candidate = bool(binding and binding.get("registry_id") and binding.get("video") == url)
            if binding is None:
                binding = {"claim_path": path}
                bindings.append(binding)
            binding.update(media_state="DOCTOR_MAY_ADD",
                reason_code="REGISTRY_MEDIA_CONTENT_REVIEW_REQUIRED",
                reason="Preview and confirm this demonstration for the exercise, or accept without a video.")
            if registry_candidate:
                binding["preview_candidate_url"] = url
            else:
                for field in ("preview_candidate_url", "repreview_url", "repreview_expires_at", "video"):
                    binding.pop(field, None)
            binding.pop("accepted_without_video", None)
            exercise.update(
                video_url="",
                has_video=False,
                media_state=AWAITING_CONFIRMATION if registry_candidate else "unavailable",
            )
            exercise.pop("video_source", None)
            exercise.pop("media_asset_id", None)
    return projected


# The delivered state of an exercise whose registry video awaits the doctor's
# confirmation for this plan (RG-6; pipeline/registry_binding.AWAITING_CONFIRMATION).
AWAITING_CONFIRMATION = "awaiting_confirmation"


def awaiting_registry_confirmation(result: dict[str, Any], path: str) -> bool:
    """An open media question at `path` that offers a registry video to confirm."""
    bindings = ((result.get("__meta") or {}).get("safety") or {}).get("media_bindings") or []
    return any(
        isinstance(binding, dict)
        and binding.get("claim_path") == path
        and binding.get("media_state") == "DOCTOR_MAY_ADD"
        and str(binding.get("preview_candidate_url") or "").strip()
        and binding.get("accepted_without_video") is not True
        for binding in bindings
    )


def validate_video_edits(original: dict[str, Any], edited: dict[str, Any]) -> None:
    """A whole-plan edit cannot introduce a URL that bypasses confirmation."""
    old = {}
    for pi, phase in enumerate(original.get("phases") or []):
        for ei, exercise in enumerate(phase.get("exercises") or []):
            old[f"phases.{pi}.exercises.{ei}"] = exercise
    for pi, phase in enumerate(edited.get("phases") or []):
        for ei, exercise in enumerate(phase.get("exercises") or []):
            path = f"phases.{pi}.exercises.{ei}"
            url = str(exercise.get("video_url") or "").strip()
            if not url:
                continue
            before = old.get(path) or {}
            if any(
                url == str(candidate.get("video_url") or "").strip()
                and confirmed_media(original, old_path, candidate)
                for old_path, candidate in old.items()
            ):
                # Any change to this previously confirmed exercise follows the
                # same invalidation path, including a move plus clinical edit.
                continue
            if url == str(before.get("video_url") or "").strip() and exercise.get(
                "name"
            ) == before.get("name"):
                continue
            # Moving an unchanged exercise retains its existing demonstration.
            if any(
                url == candidate.get("video_url")
                and exercise_fingerprint(exercise) == exercise_fingerprint(candidate)
                for candidate in old.values()
            ):
                continue
            raise ValueError(
                "Preview and confirm a new demonstration before attaching it to this exercise."
            )


def rebind_confirmed_media(original: dict[str, Any], edited: dict[str, Any]) -> None:
    """Keep confirmations on unchanged exercises when a doctor reorders rows."""
    existing = (original.get("__meta") or {}).get("confirmed_media") or {}
    bindings = {}
    claimed_assets = set()
    for pi, phase in enumerate(edited.get("phases") or []):
        for ei, exercise in enumerate(phase.get("exercises") or []):
            path = f"phases.{pi}.exercises.{ei}"
            if not str(exercise.get("video_url") or "").strip():
                exercise.pop("video_source", None)
                exercise.pop("media_asset_id", None)
            for binding in existing.values():
                if (
                    binding.get("asset_id") not in claimed_assets
                    and binding.get("url") == exercise.get("video_url")
                    and binding.get("exercise_fingerprint") == exercise_fingerprint(exercise)
                ):
                    bindings[path] = dict(binding)
                    claimed_assets.add(binding.get("asset_id"))
                    break
            else:
                previous = next(
                    (
                        binding
                        for binding in existing.values()
                        if binding.get("url") == exercise.get("video_url")
                    ),
                    None,
                )
                if previous is not None:
                    # A changed exercise is a new clinical binding. Remove
                    # stale playback/confirmation claims and expose the real
                    # unresolved question; never silently imply re-approval.
                    for field in _MEDIA_FIELDS:
                        exercise.pop(field, None)
                    exercise.update(video_url="", has_video=False, media_state="unavailable")
                    questions = (
                        edited.setdefault("__meta", {})
                        .setdefault("safety", {})
                        .setdefault("media_bindings", [])
                    )
                    question = next(
                        (value for value in questions if value.get("claim_path") == path), None
                    )
                    if question is None:
                        question = {"claim_path": path}
                        questions.append(question)
                    question.update(
                        media_state="DOCTOR_MAY_ADD",
                        reason="The exercise changed; preview and confirm its demonstration again, or accept without a video.",
                    )
                    # A candidate to preview again is not an active video or a
                    # confirmation. Keep its address for one hour so a dose edit
                    # does not force the clinician to find the source again.
                    question.update(
                        repreview_url=previous["url"],
                        repreview_expires_at=(
                            datetime.now(timezone.utc) + timedelta(hours=1)
                        ).isoformat(),
                    )
    if existing:
        edited.setdefault("__meta", {})["confirmed_media"] = bindings


def rebind_positional_metadata(original: dict[str, Any], edited: dict[str, Any]) -> tuple[dict, dict]:
    """Move server questions/provenance with surviving exercises after deletion.

    Exact content wins. A unique same-name exercise in the same phase can keep
    its registry/question identity when the doctor edits its dose. Uncertain
    identities lose provenance. Open questions remain on possible unmatched
    survivors so renaming cannot silently answer a required media decision.
    """
    positions = {}
    ambiguous = {}
    old_phases = original.get("phases") or []
    new_phases = edited.get("phases") or []

    def phase_number(value: Any) -> int | None:
        # Preserve numeric-string legacy ids without guessing malformed ids.
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return value
        if isinstance(value, str) and value.strip().isdecimal() and int(value.strip()) > 0:
            return int(value.strip())
        return None

    old_numbers = [
        phase_number(phase.get("phase_number", i + 1)) for i, phase in enumerate(old_phases)
    ]
    new_numbers = [
        phase_number(phase.get("phase_number", i + 1)) for i, phase in enumerate(new_phases)
    ]
    old_number_counts, new_number_counts = Counter(old_numbers), Counter(new_numbers)
    old_rows = {
        f"phases.{pi}.exercises.{ei}": row
        for pi, phase in enumerate(old_phases)
        for ei, row in enumerate(phase.get("exercises") or [])
    }
    new_rows = {
        f"phases.{pi}.exercises.{ei}": row
        for pi, phase in enumerate(new_phases)
        for ei, row in enumerate(phase.get("exercises") or [])
    }
    old_fingerprints = {path: exercise_fingerprint(row) for path, row in old_rows.items()}
    new_fingerprints = {path: exercise_fingerprint(row) for path, row in new_rows.items()}
    old_counts, new_counts = Counter(old_fingerprints.values()), Counter(new_fingerprints.values())
    new_by_fingerprint = {fingerprint: path for path, fingerprint in new_fingerprints.items()}

    def unique_phase(path: str, numbers: list[int | None], counts: Counter) -> bool:
        number = numbers[int(path.split(".")[1])]
        return number is not None and counts[number] == 1

    # Repeated visible content is not a registry identity: different catalogue
    # rows can have identical names/doses, and a copied row creates a new
    # occurrence. Only preexisting repetitions with the same trusted sidecar
    # identity can use the unchanged-phase occurrence shortcut below.
    old_identity_candidates: dict[str, set[str]] = {}
    for entry in (original.get("__meta") or {}).get("exercise_provenance") or []:
        if not isinstance(entry, dict):
            continue
        number = phase_number(entry.get("phase_number"))
        if number is None or old_number_counts[number] != 1:
            continue
        path = f"phases.{old_numbers.index(number)}.exercises.{entry.get('index')}"
        if path not in old_rows:
            continue
        name = str(entry.get("name") or "").strip().casefold()
        if name and name != str(old_rows[path].get("name") or "").strip().casefold():
            continue
        identity = str(entry.get("exercise_id") or "")
        if identity:
            old_identity_candidates.setdefault(path, set()).add(identity)

    def stable_repeated_identity(fingerprint: str) -> bool:
        if new_counts[fingerprint] > old_counts[fingerprint]:
            return False
        if old_counts[fingerprint] == 1:
            return True
        occurrences = [path for path, value in old_fingerprints.items() if value == fingerprint]
        # A non-exercise edit must not erase distinct trusted identities when
        # every repeated occurrence still occupies its unchanged unique phase.
        # Once a peer disappears, changes or is copied, that proof is absent.
        if new_counts[fingerprint] == old_counts[fingerprint] and all(
            int(path.split(".")[1]) in unchanged_phases for path in occurrences
        ):
            return True
        identities = [old_identity_candidates.get(path, set()) for path, value in old_fingerprints.items()
                      if value == fingerprint]
        return all(len(value) == 1 for value in identities) and len(set.union(*identities)) == 1

    unchanged_phases = {}
    for old_pi, number in enumerate(old_numbers):
        if number is None or old_number_counts[number] != 1 or new_number_counts[number] != 1:
            continue
        new_pi = new_numbers.index(number)
        old_sequence = [exercise_fingerprint(row) for row in old_phases[old_pi].get("exercises") or []]
        new_sequence = [exercise_fingerprint(row) for row in new_phases[new_pi].get("exercises") or []]
        if old_sequence == new_sequence and len(set(old_sequence)) == len(old_sequence):
            unchanged_phases[old_pi] = new_pi

    # Identical ordered contents in a unique unchanged phase prove an existing
    # occurrence only after the global copy/conflicting-identity checks above.
    for old_pi, new_pi in unchanged_phases.items():
        old_sequence = [exercise_fingerprint(row) for row in old_phases[old_pi].get("exercises") or []]
        for ei in range(len(old_sequence)):
            if stable_repeated_identity(old_sequence[ei]):
                positions[f"phases.{old_pi}.exercises.{ei}"] = f"phases.{new_pi}.exercises.{ei}"

    # Reserve globally unique complete identities before considering dose edits.
    # Exact survivors can move across phases or shift when an earlier phase is
    # removed. Duplicate fingerprints are not evidence of which row survived.
    for old_path, fingerprint in old_fingerprints.items():
        if old_counts[fingerprint] == new_counts[fingerprint] == 1:
            target = new_by_fingerprint[fingerprint]
            if unique_phase(old_path, old_numbers, old_number_counts) and unique_phase(
                target, new_numbers, new_number_counts
            ):
                positions[old_path] = target
    old_names = {
        path: str(row.get("name") or "").strip().casefold() for path, row in old_rows.items()
    }
    new_names = {
        path: str(row.get("name") or "").strip().casefold() for path, row in new_rows.items()
    }
    claimed = set(positions.values())
    open_old_names = Counter(name for path, name in old_names.items() if path not in positions)
    open_new_names = Counter(name for path, name in new_names.items() if path not in claimed)
    old_phase_names = Counter((int(path.split(".")[1]), name) for path, name in old_names.items())
    new_phase_names = Counter((int(path.split(".")[1]), name) for path, name in new_names.items())
    for old_path, name in old_names.items():
        pi = int(old_path.split(".")[1])
        if (
            old_path in positions
            or not name
            or open_old_names[name] != 1
            or open_new_names[name] != 1
            or old_phase_names[(pi, name)] != 1
            or new_phase_names[(pi, name)] != 1
        ):
            continue
        # Name-only dose edits retain the existing same-phase contract. A
        # phase move/renumbering needs the exact fingerprint proof above.
        # Exact peers in other phases are already accounted for, but duplicate
        # names in this original phase remain ambiguous even after a peer match.
        matches = [
            path
            for path, candidate in new_names.items()
            if path not in claimed and candidate == name and int(path.split(".")[1]) == pi
        ]
        if len(matches) == 1 and unique_phase(old_path, old_numbers, old_number_counts):
            target = matches[0]
            if (
                unique_phase(target, new_numbers, new_number_counts)
                and old_numbers[pi] == new_numbers[pi]
            ):
                positions[old_path] = target
                claimed.add(target)
    # Uncertain survivors can be in any phase. Reopen a dropped canonical URL
    # wherever it remains, never reclassify it as doctor-confirmed provenance.
    unmatched = [path for path in new_rows if path not in claimed]
    ambiguous = {path: unmatched for path in old_rows if path not in positions}
    meta = edited.get("__meta") or {}
    provenance = []
    for entry in meta.get("exercise_provenance") or []:
        number = phase_number(entry.get("phase_number"))
        if number is None or old_number_counts[number] != 1:
            continue
        # Sidecar ids are phase numbers; question paths use actual array
        # positions. Nonsequential ids must not be treated as index + 1.
        old_path = f"phases.{old_numbers.index(number)}.exercises.{entry.get('index')}"
        target = positions.get(old_path)
        if target:
            target_phase = int(target.split(".")[1])
            target_number = new_numbers[target_phase]
            if target_number is None or new_number_counts[target_number] != 1:
                continue
            entry["phase_number"], entry["index"] = (
                target_number,
                int(target.split(".")[3]),
            )
            provenance.append(entry)
    if "exercise_provenance" in meta:
        meta["exercise_provenance"] = provenance
        # Holes are deliberate unresolved identities. The writer must not fill
        # them with another surviving entry through a legacy name-only lookup.
        meta["exercise_provenance_binding"] = "authoritative_positions_v1"
    safety = meta.get("safety") or {}
    media = []
    for entry in safety.get("media_bindings") or []:
        target = positions.get(entry.get("claim_path"))
        if target:
            entry["claim_path"] = target
            media.append(entry)
        elif entry.get("media_state") == "DOCTOR_MAY_ADD":
            # Renamed or identical rows cannot prove which original question
            # survived. Preserve the decision, but not a prior video candidate
            # whose association with this changed movement is uncertain.
            for candidate in ambiguous.get(entry.get("claim_path"), []):
                if not any(value.get("claim_path") == candidate for value in media):
                    question = {**entry, "claim_path": candidate}
                    question.pop("registry_id", None)
                    question.pop("video", None)
                    question.pop("preview_candidate_url", None)
                    question.pop("registry_content_review", None)
                    question.pop("bound_exercise_fingerprint", None)
                    question.pop("repreview_url", None)
                    question.pop("repreview_expires_at", None)
                    media.append(question)
        elif entry.get("media_state") == "BOUND":
            # A lost registry identity must not reclassify its old URL as a
            # doctor-added demonstration merely because the URL survived an
            # ambiguous whole-plan edit. Offer the actual old resource for a
            # fresh preview; do not keep a false canonical binding.
            for candidate in ambiguous.get(entry.get("claim_path"), []):
                exercise = exercise_at(edited, candidate)
                attached = str((exercise or {}).get("video_url") or "").strip()
                if not exercise or not attached or attached != entry.get("video"):
                    continue
                for field in _MEDIA_FIELDS:
                    exercise.pop(field, None)
                exercise.update(video_url="", has_video=False, media_state="unavailable")
                question = next(
                    (value for value in media if value.get("claim_path") == candidate), None
                )
                if question is None:
                    question = {"claim_path": candidate}
                    media.append(question)
                question.pop("registry_id", None)
                question.pop("video", None)
                question.update(
                    media_state="DOCTOR_MAY_ADD",
                    reason="The edited movement no longer has an unambiguous registry binding; review its demonstration again or accept without a video.",
                    repreview_url=attached,
                    repreview_expires_at=(
                        datetime.now(timezone.utc) + timedelta(hours=1)
                    ).isoformat(),
                )
    if "media_bindings" in safety:
        safety["media_bindings"] = media
    return positions, ambiguous
