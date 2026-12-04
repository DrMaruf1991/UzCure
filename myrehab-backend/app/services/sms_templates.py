"""SMS Template Registry — i18n-ready.

Templates are stored as {template_name: {lang_code: template_string}}.
Default language is Uzbek ("uz"). Add new languages by adding entries.

Usage:
    from app.services.sms_templates import render_sms, template_exists
    msg = render_sms("account_setup_link", {"url": "https://..."})
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

DEFAULT_LANG = "uz"

# ─── Template Registry ───────────────────────────────────────────────────────
# All templates use Python .format() style: {param_name}
# Char limits: Eskiz allows 159 chars per SMS segment.
# SECURITY: Never store plaintext passwords in template params that persist in DB.

SMS_TEMPLATES: dict[str, dict[str, str]] = {
    # OTP for new user registration.
    # TextUp moderates message content and only delivers text matching an APPROVED
    # template on the account. This wording matches the approved UzCure template
    # (id 06311d76-79d5-4026-90bd-ffe75d9a9566, set as TEXTUP_TEMPLATE_ID), whose
    # verified pattern is:
    #     UzCure saytiga kirish uchun tasdiqlash kodingiz %w+ Kodni hech kimga bermang.
    # `%w+` is TextUp's variable mask for the code. Do NOT reword either OTP string
    # without re-registering and re-approving the template — sends will be rejected
    # with "message does not match template pattern".
    "register_otp": {
        "uz": "UzCure saytiga kirish uchun tasdiqlash kodingiz {otp}. Kodni hech kimga bermang.",
    },
    # OTP for password reset flow — same approved template (see above).
    "reset_password_otp": {
        "uz": "UzCure saytiga kirish uchun tasdiqlash kodingiz {otp}. Kodni hech kimga bermang.",
    },
    # One-time account setup link — all roles (patient, doctor, clinic_admin, etc.)
    # ~72 prefix chars + ~32 token in URL = well under 159 limit
    "account_setup_link": {
        "uz": "UzCure: Akkountingiz yaratildi. 48 soat ichida parolni o'rnating: {url}",
    },
    # Legacy: clinic admin welcome with temp password (kept for reference; prefer setup link)
    "clinic_admin_welcome": {
        "uz": (
            "UzCure: Siz uchun admin akkaunti yaratildi. Login: {phone}. "
            "Parol: {password}. XAVFSIZLIK UCHUN UNI HECH KIMGA BERMANG, "
            "BIRINCHI KIRISHDA ALMASHTIRING."
        ),
    },
}


def render_sms(
    template_name: str,
    params: dict,
    lang: str = DEFAULT_LANG,
) -> str:
    """Render an SMS template with given params.

    Falls back to DEFAULT_LANG if the requested language is not available.

    Raises:
        ValueError: Template name unknown or required params missing.
    """
    lang_map = SMS_TEMPLATES.get(template_name)
    if lang_map is None:
        raise ValueError(f"Unknown SMS template: '{template_name}'")

    template = lang_map.get(lang) or lang_map.get(DEFAULT_LANG)
    if template is None:
        raise ValueError(f"No template for '{template_name}' in any language")

    try:
        message = template.format(**params)
    except KeyError as exc:
        raise ValueError(f"Missing param {exc} for SMS template '{template_name}'") from exc

    if len(message) > 159:
        logger.warning(
            "[SMS] Template '%s' renders to %d chars (limit 159): %.40s…",
            template_name,
            len(message),
            message,
        )
    return message


def template_exists(name: str) -> bool:
    """Return True if template_name is registered."""
    return name in SMS_TEMPLATES
