"""Read/edit/delivery authority for a versioned English master.

The signed generation artifact stays immutable. Doctor edits create a current
master in server-owned metadata and retire every derived presentation whose
presented text the edit changed; an unaffected one is rebound to the new
revision with its verified text.

A doctor edits in the language they read (requirement 1): an edit saved from a
current presentation is turned into an English-master edit by
`localized_edit.edited_view_to_master`, and the sentences the doctor wrote stay
pending on the master until a refresh puts them into verified English.
"""
from copy import deepcopy
from typing import Any

from .plan_presentations import (
    MASTER_CONTRACT, LANGUAGES, revise_master, invalidate_presentations, materialize_presentation,
    pending_localized_edit, clinical_body, master_revision_of, presentation_texts, LOCALIZED_EDIT_KEY,
    project_review,
)
from ..domain.approval_refusals import ApprovalRefusal
from ..domain.errors import JobNotApprovable


def active_contract(result: dict) -> tuple[dict, dict] | None:
    meta = result.get("__meta")
    meta = meta if isinstance(meta, dict) else {}
    artifact = meta.get("artifact")
    artifact = artifact if isinstance(artifact, dict) else {}
    source = meta if "clinical_master" in meta else artifact
    master = source.get("clinical_master")
    if not isinstance(master, dict):
        return None
    views = source.get("plan_presentations")
    return master, views if isinstance(views, dict) else {}


def _declared_contract(result: dict) -> bool:
    meta = result.get("__meta")
    if not isinstance(meta, dict):
        return False
    artifact = meta.get("artifact")
    return any(key in meta or (isinstance(artifact, dict) and key in artifact)
               for key in ("clinical_master", "plan_presentations"))


def _presentation_row(views: dict, language: str) -> dict:
    if language not in LANGUAGES:
        return {"state": "INVALID"}
    rows = views.get("presentations")
    if not isinstance(rows, dict):
        return {"state": "INVALID"} if rows is not None else {}
    row = rows.get(language)
    if not isinstance(row, dict):
        return {} if row is None else {"state": "INVALID"}
    state = row.get("state", "MISSING")
    if not isinstance(state, str) or state not in {"READY", "MISSING", "UNVERIFIED", "BUDGET_EXHAUSTED", "STALE", "INVALID"}:
        return {**row, "state": "INVALID"}
    return row


def _valid_master(master: dict) -> bool:
    try:
        if (master.get("contract_version") != MASTER_CONTRACT or master.get("language") != "en"
                or not isinstance(master.get("plan"), dict)
                or master_revision_of(master) != master.get("revision")):
            return False
        declared = master.get(LOCALIZED_EDIT_KEY)
        if declared is not None and not isinstance(declared, dict):
            return False
        pending = pending_localized_edit(master)
        return pending is None or _valid_pending_view(master, pending)
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        return False


def _valid_pending_view(master: dict, pending: dict) -> bool:
    """The exact saved-draft contract produced by localized_edit.pending_master."""
    changed, displayed = pending.get("text_by_path"), pending.get("view_text_by_path")
    if pending.get("language") not in LANGUAGES or not isinstance(changed, dict) or not isinstance(displayed, dict):
        return False
    if not changed or any(not isinstance(path, str) or not isinstance(text, str)
                          for values in (changed, displayed) for path, text in values.items()):
        return False
    source = presentation_texts(master["plan"])
    return (displayed.keys() == source.keys()
            and all(path in source and source[path] == text and displayed[path] == text
                    for path, text in changed.items()))


def held_sentences_blocker(result: dict) -> dict | None:
    """{language, paths} of the first language delivered with held sentences (decision 2), or None."""
    contract = active_contract(result)
    if contract is None:
        return None
    master, views = contract
    if views.get("master_revision") != master.get("revision"):
        return None
    for language in LANGUAGES[1:]:
        row = _presentation_row(views, language)
        held = row.get("held_paths") if row.get("state") == "READY" else None
        if isinstance(held, dict) and held:
            return {"language": language, "paths": sorted(str(path) for path in held)}
    # The doctor-facing review is read in the requested language (presentation_blocker):
    # its held texts (`disclosure.<id>`, `requirement.<n>`) hold the release the same way.
    requested = views.get("requested_language")
    review = views.get("review")
    if requested in LANGUAGES[1:] and isinstance(review, dict):
        row = (review.get("languages") or {}).get(requested) or {}
        held = row.get("held_paths") if row.get("state") == "READY" else None
        if isinstance(held, dict) and held:
            return {"language": requested, "paths": sorted(str(path) for path in held)}
    return None


def presentation_blocker(result: dict) -> dict | None:
    """The first presentation that keeps this plan from release, or None.

    RELEASE MEANS FOUR SYNCHRONIZED PRESENTATIONS (auditor R20, owner's ONE
    canonical plan / FOUR synchronized outputs). The requested language used to
    be the only one checked, so an English-only plan whose three other
    languages were MISSING was approvable and delivered; a patient or caregiver
    reading another language then had nothing current. Every language must
    materialize against the master's own revision. The requested language is
    named first; the details keep their one-language shape.
    """
    contract = active_contract(result)
    if contract is None:
        # Historical payloads remain readable through project_presentation;
        # absence of release evidence cannot authorize a new approval.
        return {"language": "en", "state": "MISSING"}
    master, views = contract
    requested = views.get("requested_language")
    order = ([requested] if requested in LANGUAGES else []) + [lang for lang in LANGUAGES if lang != requested]
    if requested not in LANGUAGES or views.get("master_revision") != master.get("revision"):
        state = _presentation_row(views, requested).get("state", "MISSING")
        return {"language": requested if requested in LANGUAGES else "en",
                "state": state if state in {"MISSING", "UNVERIFIED", "BUDGET_EXHAUSTED", "STALE"} else "INVALID"}
    for language in order:
        row = _presentation_row(views, language)
        try:
            materialize_presentation(master, row, expected_language=language)
        except (ValueError, KeyError, TypeError, IndexError):
            state = row.get("state", "MISSING")
            return {"language": language,
                    "state": state if state in {"MISSING", "UNVERIFIED", "BUDGET_EXHAUSTED", "STALE"} else "INVALID"}
    # The doctor-facing review (safety review, disclosures, open requirements) is read by the approving doctor
    # in the plan's requested language; the patient receives the plan body, gated in all four languages above.
    # So the review gates release in the requested language only (an English plan's review is its master).
    # Every other language never shows English review text either way: project_review withholds it at read.
    if requested == "en":
        return None
    review = views.get("review")
    if isinstance(review, dict):
        row = (review.get("languages") or {}).get(requested) or {}
        if row.get("state") != "READY":
            return {"language": requested, "state": "UNVERIFIED", "scope": "doctor_review"}
    elif _has_doctor_review_text(result) and not _is_doctor_draft_result(result):
        # A job derived before the review scope existed has its doctor-facing review in English only, so the
        # doctor of a non-English plan cannot read it in the plan's language (Fable audit 7 F3).
        return {"language": requested, "state": "MISSING", "scope": "doctor_review"}
    return None


def _is_doctor_draft_result(result: dict) -> bool:
    """A doctor-written draft (no AUTHOR/VERIFY, so never a review scope): owner d34, the doctor writes the plan
    and approves it; its review text is the typed cause, not generated prose to translate (Fable audit 8 #1)."""
    from .doctor_draft import is_doctor_draft

    return is_doctor_draft(((result.get("__meta") or {}).get("artifact") or {}) if isinstance(result, dict) else {})


def _has_doctor_review_text(result: dict) -> bool:
    """Whether the result carries doctor-facing review prose (disclosures or the safety review's sentences)."""
    from .safety_review_localization import safety_review_disclosures

    artifact = ((result.get("__meta") or {}).get("artifact") or {}) if isinstance(result, dict) else {}
    if any(isinstance(row, dict) and str(row.get("text") or "").strip()
           for row in artifact.get("disclosure_provenance") or []):
        return True
    review = artifact.get("safety_review")
    return isinstance(review, dict) and bool(safety_review_disclosures(review))


def _requested_state(master: dict, views: dict) -> str:
    """The state of the requested language alone (the release gate reads all four)."""
    requested = views.get("requested_language")
    row = _presentation_row(views, requested)
    try:
        if requested not in LANGUAGES or views.get("master_revision") != master.get("revision"):
            raise ValueError("invalid presentation contract")
        materialize_presentation(master, row, expected_language=requested)
    except (ValueError, KeyError, TypeError, IndexError):
        state = row.get("state", "MISSING")
        return state if state in {"MISSING", "UNVERIFIED", "BUDGET_EXHAUSTED", "STALE"} else "INVALID"
    return "READY"


def require_requested_presentation(result: dict) -> None:
    details = presentation_blocker(result)
    if details:
        raise JobNotApprovable("A plan presentation is not ready for delivery.",
            reason=ApprovalRefusal.PRESENTATION_NOT_READY, details=details)
    held = held_sentences_blocker(result)
    if held:
        raise JobNotApprovable("Unconfirmed presentation sentences must be resolved before delivery.",
            reason=ApprovalRefusal.PRESENTATION_TEXT_HELD, details=held)


def validate_master_edit(result: dict, *, edited_language: str | None, expected_master_revision: str | None) -> None:
    """An edit names the presentation it was made in and the master it was made against.

    Any of the four languages may be edited (requirement 1). The language must
    be named: an unnamed edit cannot be told apart from a translated body sent
    as if it were the English master. The view edited must be the one current
    for this master - its READY presentation, or, while the doctor's own edit
    awaits normalization, that edit in its own language.
    """
    contract = active_contract(result)
    if edited_language not in LANGUAGES:
        raise JobNotApprovable("Name the plan language this edit was made in.", reason=ApprovalRefusal.MASTER_EDIT_REQUIRED)
    if contract is None:
        return
    master, views = contract
    if master.get("contract_version") != MASTER_CONTRACT or expected_master_revision != master.get("revision"):
        raise JobNotApprovable("The English master changed. Reload it before editing.", reason=ApprovalRefusal.STALE_MASTER_REVISION)
    pending = pending_localized_edit(master)
    if pending and pending.get("language") != edited_language:
        raise JobNotApprovable("The plan view you edited is not current.", reason=ApprovalRefusal.PRESENTATION_NOT_READY,
                               details={"language": edited_language, "state": "STALE"})
    if not pending and edited_language != "en":
        from .localized_edit import LocalizedEditRefused, current_view

        try:
            current_view(master, views, edited_language)
        except LocalizedEditRefused as refused:
            raise JobNotApprovable("The plan view you edited is not current.", reason=ApprovalRefusal.PRESENTATION_NOT_READY,
                                   details={"language": refused.language, "state": refused.state}) from None


def master_body(result: dict) -> dict:
    """The stored result with the active master's plan as its body, unprojected.

    For a master holding a pending localized edit this is the master as stored
    (English, with the doctor's pending sentences at their paths) - the form an
    edit converted by `localized_edit.edited_view_to_master` is compared with.
    """
    contract = active_contract(result)
    if contract is None:
        if _declared_contract(result):
            raise ValueError("invalid declared clinical master")
        return result
    master, _ = contract
    if not _valid_master(master):
        raise ValueError("invalid clinical master")
    if not pending_localized_edit(master):
        # Internal: the English master itself, never a reader's view (the owner's never-English rule governs
        # what a READER is served; the server's own master comparisons read the master).
        body, _ = _project_view(result, "en", internal=True)
        return body
    return {**deepcopy(result), **deepcopy(clinical_body(master["plan"])), "output_language": "en"}


def refresh_master_after_edit(before: dict, edited: dict, registry_rows: Any = (),
                              localized: dict | None = None, *, initial_language: str | None = None) -> None:
    """`registry_rows`: the registry rows of exercises the doctor selected in this
    edit, bound into the revised master so their reviewed wording is presented.

    `localized`: an edit made in a presentation (`localized_edit.edited_view_to_master`
    output: language, pending, saved, mapped). Its pending sentences stay on the
    revised master, verbatim with their language, and every presentation of it
    is not current until a refresh normalizes them."""
    contract = active_contract(before)
    if contract is None:
        from .plan_presentations import make_master, empty_presentations, presentation_texts
        from .localized_edit import pending_master, mark_presentations_pending

        if initial_language not in LANGUAGES:
            raise JobNotApprovable("Name the plan language this edit was made in.", reason=ApprovalRefusal.MASTER_EDIT_REQUIRED)
        body = {key: deepcopy(value) for key, value in edited.items() if key != "__meta"}
        current = make_master(body, registry_rows)
        if initial_language != "en":
            # These words are source-language input, not verified English.
            # Existing refresh normalizes and independently checks them.
            texts = presentation_texts(body)
            current = pending_master(current, language=initial_language, body=body,
                                     pending=texts, saved=texts, mapped={})
        views = empty_presentations(current, initial_language)
        if pending_localized_edit(current):
            mark_presentations_pending(views, current)
        meta = edited.setdefault("__meta", {})
        meta["clinical_master"] = current
        meta["plan_presentations"] = views
        meta["master_authority"] = "doctor_edit"
        return
    master, views = contract
    # Only the canonical plan's keys belong to its body. Server findings,
    # source quotes and review records are independent projections.
    body = {key: deepcopy(edited.get(key)) for key in clinical_body(master["plan"])}
    # The read API adds these annotations. They remain on the review payload,
    # but an unchanged GET/edit roundtrip must not create a new clinical master.
    # Preserve a field already present in the authoritative master; remove only
    # these known projection additions, never arbitrary unknown clinical fields.
    original = master["plan"]
    for phase_index, phase in enumerate(body.get("phases") or []):
        prior_phases = original.get("phases") or []
        prior_phase = prior_phases[phase_index] if phase_index < len(prior_phases) else {}
        for exercise_index, exercise in enumerate(phase.get("exercises") or []):
            prior_exercises = prior_phase.get("exercises") or []
            prior_exercise = prior_exercises[exercise_index] if exercise_index < len(prior_exercises) else {}
            if "dose_applicability" not in prior_exercise:
                exercise.pop("dose_applicability", None)
    for field in ("safety_alerts", "findings"):
        prior_rows = original.get(field) or []
        for index, row in enumerate(body.get(field) or []):
            prior = prior_rows[index] if index < len(prior_rows) else {}
            if isinstance(row, dict) and "finding_id" not in prior:
                row.pop("finding_id", None)
    if "output_language" in body:
        body["output_language"] = "en"
    current = revise_master(body, {key: value for key, value in master.items() if key != "localized_edit"}, registry_rows)
    if localized:
        from .localized_edit import pending_master

        current = pending_master(current, language=localized["language"], body=body, pending=localized["pending"],
                                 saved=localized["saved"], mapped=localized["mapped"])
    edited["output_language"] = "en"
    if current["revision"] == master["revision"]:
        return
    meta = edited.setdefault("__meta", {})
    meta["clinical_master"] = current
    # Only the locales whose presented sentences this revision changed are
    # affected; the others keep their verified text on the new revision (N3).
    meta["plan_presentations"] = invalidate_presentations(current, views, master)
    if pending_localized_edit(current):
        from .localized_edit import mark_presentations_pending

        mark_presentations_pending(meta["plan_presentations"], current)
    meta["master_authority"] = "doctor_edit"


def project_presentation(result: dict, language: str | None = None) -> tuple[dict, dict | None]:
    """Honor explicit presentation intent through current verified authority.

    The generation's requested language selects only an implicit read. Any
    supported explicit choice, including English, is its own verified view or
    a typed unavailable read. It never selects another language as a fallback.
    Internal canonical comparison remains strict in ``master_body``.
    """
    if language is not None and language not in LANGUAGES:
        raise ValueError("unsupported presentation language")
    contract = active_contract(result)
    if contract is None:
        return _invalid_public_view(result, language) if _declared_contract(result) else (result, None)
    master, views = contract
    selected = language or views.get("requested_language")
    if views.get("requested_language") not in LANGUAGES or selected not in LANGUAGES or not _valid_master(master):
        return _invalid_public_view(result, selected if selected in LANGUAGES else None)
    pending = pending_localized_edit(master)
    if pending:
        if language is None or selected == pending.get("language"):
            return _project_pending(result, master, views, pending, language)
        return _project_withheld(result, master, views, selected, "STALE")
    row = _presentation_row(views, selected)
    if (views.get("master_revision") != master.get("revision")
            or row.get("master_revision", master["revision"]) != master["revision"]):
        return _project_withheld(result, master, views, selected, "STALE")
    try:
        return _project_view(result, selected)
    except (ValueError, KeyError, TypeError, IndexError):
        state = row.get("state", "MISSING")
        return _project_withheld(result, master, views, selected,
                                 state if state in {"MISSING", "UNVERIFIED", "BUDGET_EXHAUSTED", "STALE"} else "INVALID")


def present_finding_subjects(projected: dict, master_plan: dict, language: str) -> None:
    """Each finding quotes its subject as THIS view presents it (Astra A-03, 2026-10-16).

    `findings[].subject` is the server's record of the item's own words: for a
    plan-origin subject that is the English master leaf at `claim_path`. The
    Russian and Uzbek views quoted it in English, tagged as the reader's
    language. The view already holds the verified translation of that leaf, so
    the subject is re-derived from the presented body exactly as the claim
    texts are; a subject that is not the leaf (a fragment, a case quote, an
    evidence line) keeps its words and states its language instead of claiming
    a translation: `subject_language` is the view's language only when the
    presented leaf replaced it, "en" for an English plan-origin subject that
    stayed English, and absent when the record cannot say (case/assessment words).
    """
    from .plan_presentations import value_at_path

    rows = projected.get("findings")
    if not isinstance(rows, list):
        return
    body = {key: value for key, value in projected.items() if key != "__meta"}
    presented_rows = []
    for row in rows:
        if not isinstance(row, dict):
            presented_rows.append(row)
            continue
        subject = row.get("subject")
        source = str(row.get("subject_source") or "")
        path = str(row.get("claim_path") or "")
        if source != "plan" or not isinstance(subject, str) or not subject.strip():
            presented_rows.append(row)
            continue
        original = value_at_path(master_plan, path) if path else None
        presented = value_at_path(body, path) if path else None
        if (language != "en" and isinstance(original, str) and isinstance(presented, str)
                and presented.strip() and original.strip() == subject.strip()):
            presented_rows.append({**row, "subject": presented, "subject_language": language})
        else:
            presented_rows.append({**row, "subject_language": "en"})
    projected["findings"] = presented_rows


def present_claim_texts(projected: dict) -> None:
    """Each evidence row quotes the claim as THIS view presents it (Astra A-04).

    `claim_provenance[].claim_text` is a copy of the master leaf at `claim_path`
    (claim_provenance_projection: "exact leaf bytes/values"). A copy is derived,
    never stored English in a Russian or Uzbek view (live ru job 07839c4d: 41 of
    61 rows English, marked as the reader's language), so it is re-derived from
    the presented body; a path the view does not present quotes nothing.
    """
    import json

    from .plan_presentations import value_at_path

    rows = projected.get("claim_provenance")
    if not isinstance(rows, list):
        return
    body = {key: value for key, value in projected.items() if key != "__meta"}
    presented_rows = []
    for row in rows:
        if not isinstance(row, dict):
            presented_rows.append(row)
            continue
        value = value_at_path(body, str(row.get("claim_path") or ""))
        text = value if isinstance(value, str) else (
            "" if value is None else json.dumps(value, ensure_ascii=False, sort_keys=True))
        presented_rows.append({**row, "claim_text": text})
    projected["claim_provenance"] = presented_rows


def _invalid_public_view(result: dict, selected: str | None) -> tuple[dict, dict]:
    """No valid authority means no body, fabricated revision or legacy downgrade."""
    meta = result.get("__meta")
    meta = meta if isinstance(meta, dict) else {}
    artifact = meta.get("artifact")
    source = meta if "clinical_master" in meta else artifact if isinstance(artifact, dict) else {}
    views = source.get("plan_presentations")
    requested = views.get("requested_language") if isinstance(views, dict) else None
    requested = requested if requested in LANGUAGES else None
    selected = selected or requested
    projected = {key: deepcopy(value) for key, value in result.items() if key in {"__meta", "findings"}}
    projected["output_language"] = selected
    if selected:
        project_review(projected, views.get("review") if isinstance(views, dict) else None, selected)  # F4
    info = {"contract_version": MASTER_CONTRACT, "scope": "plan_body",
            "master_revision": None, "presentation_revision": None,
            "requested_language": requested, "requested_view_language": selected,
            "displayed_language": selected, "view_state": "INVALID", "requested_state": "INVALID",
            "authority": meta.get("master_authority", "generated"), "editable": False,
            "available_languages": [], "locale_states": dict.fromkeys(LANGUAGES, "INVALID"),
            "fallback": None, "not_ready": {"state": NOT_READY, "language": selected,
                                              "view_state": "INVALID", "reason": "invalid_presentation_contract"}}
    return projected, info


def _project_view(result: dict, language: str | None = None, *, internal: bool = False) -> tuple[dict, dict | None]:
    """The plan body as one language's reader receives it, and the presentation's own account.

    LANG-2 (staging 2026-10-11: every ru/uz/uz-Cyrl job whose presentation was not
    READY was read with the English master as its plan). A non-English view is shown
    in that language or not at all: the read defaults to the language the plan was
    requested in, and when that view is not READY it carries NO plan body, states
    ``displayed_language`` = that language and ``not_ready`` = {state: NOT_READY,
    language, view_state, reason}. Only an English read (requested in English, or
    asked for explicitly) shows the English master.
    """
    contract = active_contract(result)
    if contract is None:
        return result, None
    master, views = contract
    requested = views.get("requested_language", "en")
    pending = pending_localized_edit(master)
    if pending:
        return _project_pending(result, master, views, pending, language)
    selected = language or requested
    if selected == "en" and requested in LANGUAGES and requested != "en" and not internal:
        # OWNER-REQUIREMENTS 1 (binding): a plan requested in ru, uz or uz-Cyrl is NEVER served in English -
        # not as a fallback and not on an explicit request. English stays the internal master.
        projected, info = _project_withheld(result, master, views, "en", ENGLISH_NOT_OFFERED)
        info["not_ready"]["reason"] = "english_not_served"
        return projected, info
    row = _presentation_row(views, selected)
    view_state = row.get("state", "MISSING")
    try:
        if views.get("master_revision") != master.get("revision"):
            raise ValueError("stale presentation set")
        body = materialize_presentation(master, row, expected_language=selected)
    except (ValueError, KeyError, TypeError, IndexError):
        if view_state == "READY":
            view_state = "INVALID"
        if selected != "en":
            return _project_withheld(result, master, views, selected, view_state)
        raise
    projected = {**deepcopy(result), **clinical_body(body), "output_language": selected}
    present_claim_texts(projected)
    present_finding_subjects(projected, master.get("plan") or {}, selected)
    project_review(projected, views.get("review"), selected)
    info = _presentation_info(result, master, views, selected, view_state)
    info["presentation_revision"] = row["revision"]
    # Every current presentation is editable in its own language (requirement 1);
    # a draft with no plan is the doctor's to write (plan_available false).
    info["editable"] = view_state == "READY" or info["plan_available"] is False
    return projected, info


NOT_READY = "NOT_READY"
ENGLISH_NOT_OFFERED = "NOT_OFFERED"


def _project_withheld(result: dict, master: dict, views: dict, selected: str, view_state: str) -> tuple[dict, dict]:
    """A non-English view that is not ready: the result without its plan body, and why."""
    # The English master's body fields leave the read; server-owned review records
    # (findings: worded per reader) and the result's own metadata stay.
    english_body = set(clinical_body(master.get("plan") or {}))
    projected = {key: deepcopy(value) for key, value in result.items() if key not in english_body}
    projected["output_language"] = selected
    project_review(projected, views.get("review"), selected)
    row = _presentation_row(views, selected)
    info = _presentation_info(result, master, views, selected, view_state)
    info["presentation_revision"] = row.get("revision") or master["revision"]
    info["editable"] = False
    info["not_ready"] = {"state": NOT_READY, "language": selected, "view_state": view_state,
                         "reason": str(row.get("reason") or "") or None,
                         # B2 / Fable audit 5 F4: the sentences this language could not present, with the English
                         # source the doctor writes from and the refused text as a starting point; the doctor's
                         # sentence is presented only after one independent check (attestation endpoint).
                         "sentences": [{"path": str(d.get("path")), "en": d.get("en"), "text": d.get("text"),
                                        "problem": d.get("problem")}
                                       for d in row.get("unverified_detail") or [] if isinstance(d, dict)],
                         "attestation_pending": bool((master.get("attested_presentation") or {}).get("sentences")),
                         "last_attestation": next(
                             (deepcopy(entry) for entry in reversed(((result.get("__meta") or {}).get(
                                 "presentation_attestation_history") or []))
                              if isinstance(entry, dict) and entry.get("language") == selected), None)}
    return projected, info


def _presentation_info(result: dict, master: dict, views: dict, selected: str, view_state: str) -> dict:
    meta = result.get("__meta") or {}
    current = views.get("master_revision") == master.get("revision")
    info = {"contract_version": MASTER_CONTRACT, "scope": "plan_body",
        "master_revision": master["revision"],
        "requested_language": views.get("requested_language", "en"), "displayed_language": selected,
        "requested_view_language": selected, "view_state": view_state,
        "requested_state": _requested_state(master, views),
        "authority": meta.get("master_authority", "generated"),
        "available_languages": [lang for lang in LANGUAGES if current and _ready(master, _presentation_row(views, lang), lang)],
        # NEVER ANOTHER LOCALE SILENTLY (directive W4): every locale's own state.
        # A view is its language or withheld (`not_ready`), never a fallback body.
        "fallback": None, "not_ready": None}
    # Decision 2: the sentences this delivered language holds, named for the doctor.
    selected_row = _presentation_row(views, selected)
    held = selected_row.get("held_paths") if selected_row.get("state") == "READY" else None
    info["held_sentences"] = ([{"path": str(path), "en": (d or {}).get("en"), "text": (d or {}).get("text"),
                                "problem": (d or {}).get("problem")}
                               for path, d in sorted((held or {}).items())] if isinstance(held, dict) else [])
    # The doctor-facing review's held texts of THIS view's language, in the same list
    # (one list the screen reads; its paths name their scope: disclosure.<id>,
    # requirement.<n>). Completion counts them too, so the screen's count and list agree.
    review_row = ((views.get("review") or {}).get("languages") or {}).get(selected) or {}
    review_held = review_row.get("held_paths") if review_row.get("state") == "READY" else None
    if isinstance(review_held, dict):
        info["held_sentences"].extend({"path": str(path), "en": (d or {}).get("en"), "text": (d or {}).get("text"),
                                       "problem": (d or {}).get("problem"), "scope": "doctor_review"}
                                      for path, d in sorted(review_held.items()))
    # A delivered view with held sentences is attested the same way a withheld one was
    # (B2): the read states the pending hold and the last check's outcome for every
    # view, not only inside `not_ready` (which a delivered view does not carry).
    info["attestation_pending"] = bool((master.get("attested_presentation") or {}).get("sentences"))
    info["last_attestation"] = next(
        (deepcopy(entry) for entry in reversed((meta.get("presentation_attestation_history") or []))
         if isinstance(entry, dict) and entry.get("language") == selected), None)
    info["locale_states"] = {
        lang: ("READY" if lang in info["available_languages"]
               else _unready_state(master, views, _presentation_row(views, lang)))
        for lang in LANGUAGES
    }
    # NO PLAN, NO PLAN LANGUAGE: ONE RULE, ONE OWNER (generation_completion).
    # A technical stop's body is the server's typed notice; its four rows are
    # READY as copy, not as a plan. generation_completion has said MISSING x4
    # (no_plan_generated) since staging bbc6df55, while this contract still said
    # READY x4 and view READY: one job read stated both (staging 706f/61b8,
    # 4a69ef3, self_check language_readiness_disagrees / ready_view_without_plan).
    # The view stays the doctor's authoring draft (editable: "write the plan
    # yourself"), stated as such by plan_available false, never as a ready language.
    from .generation_completion import NO_PLAN_REASON, has_plan

    info["plan_available"] = has_plan(result)
    if not info["plan_available"]:
        info.update(available_languages=[], locale_states=dict.fromkeys(LANGUAGES, "MISSING"),
                    view_state="MISSING", requested_state="MISSING", no_plan_reason=NO_PLAN_REASON)
    return info


def _unready_state(master: dict, views: dict, row: dict) -> str:
    if views.get("master_revision") != master.get("revision"):
        return "STALE"
    state = row.get("state", "MISSING")
    return state if state in {"MISSING", "UNVERIFIED", "BUDGET_EXHAUSTED", "STALE"} else "INVALID"


def _ready(master: dict, row: dict, language: str) -> bool:
    try:
        materialize_presentation(master, row, expected_language=language)
        return True
    except (ValueError, KeyError, TypeError, IndexError):
        return False


def _project_pending(result: dict, master: dict, views: dict, pending: dict, language: str | None) -> tuple[dict, dict]:
    """A master whose doctor-written sentences await English: the doctor's own view.

    The only current content is what the doctor saved, in the language they
    saved it in; it is shown as that, marked STALE, never as a verified
    translation or as English. It stays editable in that language, so a failed
    normalization is corrected where it was written.
    """
    from .localized_edit import pending_view

    edited_in = str(pending.get("language"))
    requested = views.get("requested_language", "en")
    row = _presentation_row(views, edited_in)
    if row.get("state") == "INVALID":
        return _invalid_public_view(result, language or edited_in)
    projected = {**deepcopy(result), **clinical_body(pending_view(master)), "output_language": edited_in}
    project_review(projected, views.get("review"), edited_in)  # Fable audit 7 F4
    meta = result.get("__meta") or {}
    info = {"contract_version": MASTER_CONTRACT, "scope": "plan_body",
            "master_revision": master["revision"], "presentation_revision": row.get("revision") or master["revision"],
            "requested_language": requested, "displayed_language": edited_in,
            "requested_view_language": language or edited_in, "view_state": "STALE",
            "requested_state": "STALE", "authority": meta.get("master_authority", "doctor_edit"),
            "editable": True, "available_languages": [],
            "pending_localized_edit": {"language": edited_in,
                                       "paths": sorted(pending.get("text_by_path") or {})}}
    return projected, info
