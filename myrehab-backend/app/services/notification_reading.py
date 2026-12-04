"""One rule for showing a stored notification to a person: in the reader's language.

THE ROOT (workstream N, LIVE preview 2026-10-09). The router renders a row's
`title`/`body` once, in English, when it is emitted (the durable fallback), and
stores `template_key` + `template_params` beside them. Readers that returned
the stored copy - Doctor Today, the generic /notifications list (nurse) and the
territorial alert queue (GP/nurse) - showed English to every ru/uz/uz-Cyrl
reader, while the bell and the patient/doctor notification pages rendered the
same rows correctly. Each reader had decided the rule for itself; this module
is the one place that decides it.

A templated row is rendered for the reader. A row without a template is a
literal (a legacy row, or text a person wrote) and is shown as stored: there is
nothing to render and inventing a translation would change the record.
"""

from __future__ import annotations

from typing import Any, Optional, Tuple


def reader_language(db: Any, user_id: Optional[int], accept_language: Optional[str]) -> str:
    """The language the reader asked for: a supported Accept-Language, else the
    user's stored preference (`resolve_user_lang`, which also owns the default).

    The web sends the reader's chosen language on every request (lib/api.ts);
    a client that sends none, or one naming an unsupported language, keeps the
    stored choice instead of being answered in English.
    """
    from app.core.messages import extract_lang_from_header
    from app.services.notification_templates import resolve_user_lang

    header = (accept_language or "").strip()
    primary = header.split(",")[0].split(";")[0].strip().lower().replace("_", "-")
    named = primary.split("-")[0] in ("en", "ru", "uz")
    requested = extract_lang_from_header(header) if header and named else None
    return resolve_user_lang(db, user_id, requested_lang=requested)


def patient_names(db: Any) -> Any:
    """The per-reader patient-name resolver (W6-3: a templated row is stored
    without the patient's name, which is resolved when it is rendered)."""
    from app.services.notification_identity import PatientNames

    return PatientNames(db)


def reader_text(notification: Any, lang: Optional[str], names: Any = None) -> Tuple[str, str]:
    """(title, body) of a stored notification for a reader of `lang`.

    `names` (from `patient_names(db)`) fills the patient's name at render time;
    without it a template's name slot gets the template's own fallback.
    """
    title = getattr(notification, "title", None) or ""
    body = getattr(notification, "body", None) or ""
    key = getattr(notification, "template_key", None)
    if not key or not lang:
        return title, body
    from app.services.notification_templates import render

    params = getattr(notification, "template_params", None) or {}
    if names is not None:
        params = names.params(params, getattr(notification, "patient_id", None), lang)
    return render(key, lang, params, fallback_title=title, fallback_body=body)
