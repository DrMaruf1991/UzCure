"""MyHub content names the script it is served in; nothing is transliterated at runtime (S10).

Staging 2026-10-11 (staging-probes/S10): a doctor reading in Uzbek Cyrillic was served the
journal feed in Uzbek Latin, and nothing said so: the models store one Uzbek text (`title_uz`,
`summary_html_uz`, ...; Latin), the endpoint named no locale, and the web picked `title_uz`
for both scripts.

92be393d answered this by converting the Latin text to Cyrillic at request time
(app.core.uzbek_translit.latin_to_cyrillic). The owner ruled runtime transliteration a defect
(F-06, engine tests/unit/test_fixed_copy_is_written_in_uzbek_cyrillic.py): it misspells
("муваффақияциз"), turns quotation marks into hard signs and Cyrillicises identifiers. Uzbek
Cyrillic is WRITTEN, never derived. The journal tables hold no written Cyrillic, so the server
cannot serve it; it states the script it actually serves: `served_locale` is "uz" (Latin) for
a uz-Cyrl reader, and `requested_locale` names what the reader asked for, so the client can
say the text is not available in Cyrillic instead of presenting Latin as the reader's script.
The written Cyrillic must be produced where the text is written (the ingestion step) and
stored beside the Latin; that is a schema change outside this module.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

UZ_CYRILLIC = "uz-Cyrl"
UZ_LATIN = "uz"


def served_locale(reader_lang: Optional[str]) -> str:
    """The reader's requested locale: 'en' | 'ru' | 'uz' | 'uz-Cyrl'."""
    text = (reader_lang or "").strip().replace("_", "-").lower()
    if text in ("uz-cyrl", "uz-cyrillic", "uzbek-cyrillic"):
        return UZ_CYRILLIC
    base = text.split("-")[0]
    return base if base in ("en", "ru", "uz") else "uz"


def serve_uzbek_fields(item: Dict[str, Any], locale: str) -> Dict[str, Any]:
    """`item` naming the locale its Uzbek texts are in (`served_locale`) and the one the
    reader asked for (`requested_locale`). The texts are returned as written."""
    served = dict(item)
    served["requested_locale"] = locale
    served["served_locale"] = UZ_LATIN if locale == UZ_CYRILLIC else locale
    return served
